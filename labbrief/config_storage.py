"""Per-user settings and grants. Windows personal mode uses current-user DPAPI."""

import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from labbrief import store as s


def _protected():
    return s.PERSONAL and sys.platform == "win32"


def user_path(section, uid):
    suffix = "dpapi" if _protected() else "json"
    return s.DATA / section / f"user-{int(uid)}.{suffix}"


def read(path):
    if not path.is_file():
        return None
    data = path.read_bytes()
    if _protected():
        import win32crypt
        from win32cryptcon import CRYPTPROTECT_UI_FORBIDDEN

        _, data = win32crypt.CryptUnprotectData(data, None, None, None, CRYPTPROTECT_UI_FORBIDDEN)
    return json.loads(data.decode("utf-8"))


def write(path, record):
    data = json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8")
    if _protected():
        try:
            import win32crypt
            from win32cryptcon import CRYPTPROTECT_UI_FORBIDDEN

            data = win32crypt.CryptProtectData(data, None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN)
        except Exception:
            raise ValueError("Windows 用户配置保护失败，未保存。请检查 pywin32 和当前 Windows 账户。") from None

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
            f.write(data)
        tmp.replace(path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def clear(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        if _protected():
            raise ValueError("Windows 个人配置清除失败，请检查文件权限和占用情况。") from None
