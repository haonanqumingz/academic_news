"""Windows entry point for the single-user, loopback-only edition."""

import hashlib
import logging
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import winreg
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

import win32api
import win32con
import win32event
import winerror

from labbrief import __version__, updates

TITLE = "研讯 · Lab Brief"
ICON = Path(__file__).parent / "packaging" / "windows" / "LabBrief.ico"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "LabBriefPersonal"


@contextmanager
def serve(home, trial=False):
    # Keep a separately configured team server's credentials out of this process.
    for name in list(os.environ):
        if name.startswith(("LAB_", "WECOM_")):
            del os.environ[name]
    token = secrets.token_urlsafe(32)
    os.environ.update(
        LAB_HOME=str(home), LAB_MODE="personal", LAB_DESKTOP_TOKEN=token,
        LAB_JOBS="0" if trial else "1", LAB_WEB_CATCHUP="0" if trial else "1",
        LAB_TRIAL="1" if trial else "0",
    )
    import uvicorn
    from server import app

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        host, port = sock.getsockname()
        config = uvicorn.Config(
            app, host=host, port=port, loop="asyncio", http="h11", ws="none",
            lifespan="on", proxy_headers=False, access_log=False, log_config=None,
            timeout_graceful_shutdown=5,
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 25
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("无法启动本地文献服务")
                time.sleep(0.05)
            yield f"http://{host}:{port}/desktop/start?token={token}"
        finally:
            server.should_exit = True
            thread.join(8)
            if thread.is_alive():
                raise RuntimeError("服务仍在退出，文件操作已取消。")


def autorun(toggle=False):
    """Only enable login launch on an explicit tray click, never on startup."""
    value = f'"{sys.executable}" --background'
    access = winreg.KEY_READ | (winreg.KEY_SET_VALUE if toggle else 0)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access) as key:
        try:
            previous = winreg.QueryValueEx(key, RUN_NAME)[0]
        except FileNotFoundError:
            previous = None
        enabled = previous == value
        if toggle:
            if enabled:
                winreg.DeleteValue(key, RUN_NAME)
            else:
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, value)
            return not enabled
        return enabled


def desktop(url, home, activation, trial=False):
    import webview
    from labbrief.window_state import WindowState
    from server import app
    from webview.platforms import winforms
    from System.Drawing import Icon
    from System.Windows import Forms

    if not winforms.is_chromium:
        raise RuntimeError("需要 Microsoft Edge WebView2 运行时，请安装后重新打开研讯。")

    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["ALLOW_FILE_URLS"] = False
    width = min(1260, win32api.GetSystemMetrics(0) - 60)
    height = min(850, win32api.GetSystemMetrics(1) - 95)
    window = webview.create_window(
        TITLE + (" · 新用户体验" if trial else ""), url, width=max(800, width), height=max(550, height), min_size=(800, 550),
        text_select=True, background_color="#F8F7F3", hidden="--background" in sys.argv,
    )
    # All WinForms callbacks, including restoration, execute on the window's STA thread.
    pending = []

    def attach():
        form = window.native
        placement = WindowState(form, Forms)
        if not window.hidden:
            placement.restore()

        def pick(pdf=False):
            chosen = []

            def select():
                paths = window.create_file_dialog(
                    webview.FileDialog.OPEN if pdf else webview.FileDialog.FOLDER,
                    directory=str(Path.home()), file_types=("PDF (*.pdf)",) if pdf else (),
                )
                if paths:
                    chosen.extend(paths)

            try:
                form.Invoke(Forms.MethodInvoker(select))
            except Exception:
                raise ValueError("无法打开文件选择窗口，请重启研讯后重试。") from None
            return chosen[0] if chosen else ""

        app.state.pick_folder = pick
        app.state.pick_pdf = lambda: pick(pdf=True)

        def open_backups():
            folder = home / "backups"
            folder.mkdir(exist_ok=True)
            os.startfile(folder)

        app.state.open_backups = open_backups
        tray = Forms.NotifyIcon()
        menu = Forms.ContextMenuStrip()
        timer = Forms.Timer()
        exiting = False
        tipped = False

        def show(*_):
            if not form.Visible or form.WindowState == Forms.FormWindowState.Minimized:
                placement.restore()
            form.Show()
            form.Activate()
            form.BringToFront()

        def check_activation(*_):
            placement.remember()
            if win32event.WaitForSingleObject(activation, 0) == win32event.WAIT_OBJECT_0:
                show()

        def close(sender, event):
            nonlocal tipped
            placement.remember(closing=True)
            if not trial and not exiting and event.CloseReason == Forms.CloseReason.UserClosing:
                event.Cancel = True
                form.Hide()
                if not tipped:
                    tipped = True
                    tray.ShowBalloonTip(3000, TITLE, "仍在后台运行。双击托盘图标打开，右键可退出。",
                                        Forms.ToolTipIcon.Info)
                return
            timer.Stop()
            timer.Dispose()
            tray.Visible = False
            tray.Dispose()
            menu.Dispose()

        def quit_app(*_):
            nonlocal exiting
            exiting = True
            form.Close()

        def install(info, route):
            from labbrief import personal_backup
            from labbrief.recommendations import editor
            if pending:
                raise ValueError("已准备好更新，正在退出。")
            staging = updates.prepare(info, route, Path(sys.executable))
            if personal_backup.restoring or personal_backup.working() or editor.lock.locked() or editor.is_enriching(1):
                import shutil
                shutil.rmtree(staging, ignore_errors=True)
                raise ValueError("后台任务已开始，请稍后重试更新。")
            pending.append(("upgrade", staging, info["sha256"]))
            form.BeginInvoke(Forms.MethodInvoker(quit_app))

        trial_process = None

        def start_trial():
            nonlocal trial_process
            if trial_process and trial_process.poll() is None:
                raise ValueError("体验窗口已打开，可用 Alt+Tab 切换。")
            trial_process = updates.start(Path(sys.executable), "--trial")

        def finish_data(action):
            from labbrief import desktop_data, personal_backup, store as s
            if pending or action not in ("clear", "uninstall", "purge"):
                raise ValueError("已有操作正在进行。")
            if trial_process and trial_process.poll() is None:
                raise ValueError("请先关闭新用户体验窗口。")
            if action != "clear" and Path(sys.executable).name != "LabBrief.exe":
                raise ValueError("请先将程序文件名恢复为 LabBrief.exe。")
            if action in ("clear", "purge"):
                desktop_data.cleanup_plan(home, action == "purge")
            with s.db() as c:
                if c.execute("SELECT 1 FROM mobile_outbox WHERE due<>''").fetchone():
                    raise ValueError("请等推送结束后再操作。")
            message = {
                "clear": "确认备份后清空个人资料并重启？密钥与登录状态不会备份。",
                "uninstall": "确认卸载本程序及对应的启动项、晨报任务和快捷方式？个人资料将保留。",
                "purge": "确认卸载并永久删除本机研讯资料、密钥和备份？此操作无法撤销。",
            }[action]
            answer = win32api.MessageBox(0, message, TITLE, win32con.MB_YESNO | win32con.MB_DEFBUTTON2 |
                                         win32con.MB_ICONWARNING | win32con.MB_SETFOREGROUND)
            if answer != win32con.IDYES:
                raise ValueError("已取消，资料未更改。")
            if action == "clear":
                personal_backup.create()
            pending.append((action,))
            form.BeginInvoke(Forms.MethodInvoker(quit_app))

        if not trial and getattr(sys, "frozen", False):
            app.state.start_trial = start_trial
            app.state.finish_data = finish_data
            if Path(sys.executable).name == "LabBrief.exe":
                app.state.upgrade = install

        def toggle_startup(sender, _):
            try:
                sender.Checked = autorun(toggle=True)
            except OSError:
                Forms.MessageBox.Show("无法修改当前用户的开机启动设置。", TITLE)

        def open_data(*_):
            os.startfile(home)

        form.Icon = Icon(str(ICON))
        tray.Icon = form.Icon
        tray.Text = f"研讯 · 个人版 {__version__}"
        tray.DoubleClick += show
        for label, handler in (("打开研讯", show), ("打开数据目录", open_data)):
            item = menu.Items.Add(label)
            item.Click += handler
        if not trial and getattr(sys, "frozen", False):
            startup = menu.Items.Add("登录 Windows 后在后台启动")
            try:
                startup.Checked = autorun()
                startup.Click += toggle_startup
            except OSError:
                startup.Enabled = False
        stop = menu.Items.Add("退出研讯")
        stop.Click += quit_app
        tray.ContextMenuStrip = menu
        tray.Visible = not trial
        timer.Interval = 400
        timer.Tick += check_activation
        timer.Start()
        form.FormClosing += close

    window.events.before_show += attach
    webview.start(gui="edgechromium", private_mode=True, storage_path=str(home / "WebView2"))
    return pending


def main():
    if "--scheduled" in sys.argv and not autorun():
        return
    home = Path(os.environ["LOCALAPPDATA"]) / "LabBrief"
    if (getattr(sys, "frozen", False) and Path(sys.executable).name == "Upgrade.exe"
            and len(sys.argv) == 3 and sys.argv[1] == "--finish-update"):
        staging = Path(sys.executable).resolve().parent
        if not staging.name.startswith(".labbrief-"):
            raise ValueError("更新目录无效")
        try:
            updates.replace_files(staging, home, sys.argv[2])
        except Exception:
            win32api.MessageBox(0, "未能完成升级，请检查目录写入权限并重新打开研讯。", TITLE, win32con.MB_ICONERROR)
        return
    if "--trial" in sys.argv:
        with tempfile.TemporaryDirectory(prefix="LabBrief-trial-") as folder:
            run(Path(folder) / "LabBrief", trial=True)
        return
    run(home)


def run(home, trial=False):
    instance = hashlib.sha256(str(home).lower().encode()).hexdigest()[:20]
    activation = win32event.CreateEvent(None, False, False, "Local\\LabBrief-" + instance)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        if "--background" not in sys.argv:
            win32event.SetEvent(activation)
        return
    home.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        handlers=[RotatingFileHandler(home / "desktop.log", maxBytes=512000,
                                     backupCount=1, encoding="utf-8")],
        level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    with serve(home, trial) as url:
        pending = desktop(url, home, activation, trial)
    logging.shutdown()
    if trial or not pending:
        return
    from labbrief import desktop_data
    action, *args = pending[0]
    if action == "upgrade":
        staging, digest = args
        updates.start(staging / "Upgrade.exe", "--finish-update", digest)
    else:
        if action in ("clear", "purge"):
            desktop_data.clear(home, action == "purge")
        if action == "clear":
            activation.Close()
            updates.start(Path(sys.executable))
        elif action in ("uninstall", "purge"):
            desktop_data.uninstall(Path(sys.executable), Path(__file__).parent)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logging.exception("Windows desktop operation failed")
        reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        win32api.MessageBox(0, f"研讯操作未完成，{reason}\n请检查 %LOCALAPPDATA%\\LabBrief\\desktop.log",
                            TITLE, win32con.MB_ICONERROR)
        sys.exit(1)
