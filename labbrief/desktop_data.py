"""Personal files maintained after the desktop releases its SQLite and log handles."""
import hashlib
import os
import re
import stat
import subprocess
import time
from pathlib import Path

from labbrief import personal_backup

_FILES = {
    "personal.sqlite3", "personal.sqlite3-wal", "personal.sqlite3-shm", "personal.sqlite3-journal",
    "desktop.log", "desktop.log.1", "wx-catalog.json", "wx-extended.json", "ai4mat-public.json",
}
_CONFIGS = ("llm", "mobile_push", "weread", "window", "search", "zotero")
_PROGRAM = ("LabBrief.exe", "Quickstart.pdf", "Windows-Readme.txt")


def _guard(path):
    if path.is_symlink() or (path.exists() and
            getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("资料目录中含有链接，已停止清理。")


def cleanup_plan(home, include_backups):
    _guard(home)
    if home.name != "LabBrief" or not home.is_absolute() or not (home / "personal.sqlite3").is_file():
        raise ValueError("未找到当前个人资料库。")
    files = [home / name for name in _FILES]
    directories = []
    for name in _CONFIGS:
        folder = home / name
        _guard(folder)
        files.append(folder / "user-1.dpapi")
        directories.append(folder)
    _guard(home / "wechrss")
    files.append(home / "wechrss/user-1.json")
    directories.append(home / "wechrss")
    for cache in ("WebView2",):
        folder = home / cache
        _guard(folder)
        if folder.is_dir():
            for base, dirs, children in os.walk(folder, topdown=True):
                for node in dirs + children:
                    _guard(Path(base) / node)
                files.extend(Path(base) / name for name in children)
                directories.append(Path(base))
    if include_backups:
        folder = home / "backups"
        _guard(folder)
        if folder.is_dir():
            directories.append(folder)
            for item in folder.iterdir():
                _guard(item)
                if personal_backup._NAME.fullmatch(item.name):
                    files.append(item)
                elif item.is_dir() and re.fullmatch(r"before-\d+\.\d+\.\d+-[\w.-]+", item.name):
                    _guard(item / "program")
                    directories.extend((item, item / "program"))
                    files.extend(item / name for name in _FILES | set(_PROGRAM))
                    files.extend(item / "program" / name for name in (*_PROGRAM, "研讯.lnk"))
                    for sub in _CONFIGS:
                        _guard(item / sub)
                        directories.append(item / sub)
                        files.append(item / sub / "user-1.dpapi")
    for path in files:
        _guard(path)
        if path.exists() and not path.is_file():
            raise ValueError("个人资料路径异常，已停止清理。")
    return files, directories


def clear(home, include_backups):
    files, directories = cleanup_plan(home, include_backups)
    # Clear the database last, after potentially locked browser caches.
    files.sort(key=lambda p: p.name.startswith("personal.sqlite3"))
    for path in files:
        for attempt in range(12):
            try:
                path.unlink(missing_ok=True)
                break
            except PermissionError:
                if attempt == 11:
                    raise
                time.sleep(0.25)
    for folder in sorted(directories + [home], key=lambda p: len(p.parts), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def uninstall(exe, resources):
    """The bundled script can only remove a verified portable program and its own integrations."""
    if exe.name != "LabBrief.exe" or not exe.is_file():
        raise ValueError("请从原名为 LabBrief.exe 的程序卸载。")
    tools = resources / "packaging" / "windows"
    command = (tools / "remove.ps1").read_text(encoding="utf8")
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, LB_EXE=str(exe), LB_HASH=digest(exe),
               LB_GUIDE=digest(tools / "Quickstart.pdf"), LB_README=digest(tools / "Windows-Readme.txt"))
    subprocess.Popen([str(ps), "-NoProfile", "-NonInteractive", "-Command", command],
                     env=env, creationflags=subprocess.CREATE_NO_WINDOW, cwd=ps.parent)
