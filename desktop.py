"""Windows entry point for the single-user, loopback-only edition."""

import hashlib
import logging
import os
import secrets
import socket
import sys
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

from labbrief import __version__

TITLE = "研讯 · Lab Brief"
ICON = Path(__file__).parent / "packaging" / "windows" / "LabBrief.ico"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "LabBriefPersonal"


@contextmanager
def serve(home):
    # Keep a separately configured team server's credentials out of this process.
    for name in list(os.environ):
        if name.startswith(("LAB_", "WECOM_")):
            del os.environ[name]
    token = secrets.token_urlsafe(32)
    os.environ.update(
        LAB_HOME=str(home), LAB_MODE="personal", LAB_DESKTOP_TOKEN=token,
        LAB_JOBS="1", LAB_WEB_CATCHUP="1",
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


def desktop(url, home, activation):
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
        TITLE, url, width=max(800, width), height=max(550, height), min_size=(800, 550),
        text_select=True, background_color="#F8F7F3", hidden="--background" in sys.argv,
    )
    # All WinForms callbacks, including restoration, execute on the window's STA thread.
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
            if not exiting and event.CloseReason == Forms.CloseReason.UserClosing:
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
        if getattr(sys, "frozen", False):
            startup = menu.Items.Add("登录 Windows 后在后台启动")
            try:
                startup.Checked = autorun()
                startup.Click += toggle_startup
            except OSError:
                startup.Enabled = False
        stop = menu.Items.Add("退出研讯")
        stop.Click += quit_app
        tray.ContextMenuStrip = menu
        tray.Visible = True
        timer.Interval = 400
        timer.Tick += check_activation
        timer.Start()
        form.FormClosing += close

    window.events.before_show += attach
    webview.start(gui="edgechromium", private_mode=True, storage_path=str(home / "WebView2"))


def main():
    if "--scheduled" in sys.argv and not autorun():
        return
    home = Path(os.environ["LOCALAPPDATA"]) / "LabBrief"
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
    with serve(home) as url:
        desktop(url, home, activation)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        logging.exception("Windows startup failed")
        reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        win32api.MessageBox(0, f"启动失败，{reason}\n请检查 %LOCALAPPDATA%\\LabBrief\\desktop.log",
                            TITLE, win32con.MB_ICONERROR)
        sys.exit(1)
