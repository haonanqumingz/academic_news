"""Personal Windows WeRead session. No bearer state goes through the local HTTP API."""

import sys
import threading
from importlib.util import find_spec

from labbrief import config_storage, store as s
from labbrief.feeds import weread_web as web
from labbrief.feeds.weread_web import Unavailable

_lock = threading.RLock()
_sync = threading.Lock()
_pending = None
_notice = ""
_GENERATED_ERROR = "无法连接微信读书，请检查本机 Chrome 或 Edge 和网络。"


def _available():
    return (s.PERSONAL and sys.platform == "win32" and web.browser_path() is not None
            and find_spec("playwright") is not None)


def _path():
    path = config_storage.user_path("weread", 1)
    if not s.PERSONAL or path.suffix != ".dpapi":
        raise Unavailable("仅支持 Windows 个人版。")
    return path


def _load():
    try:
        return config_storage.read(_path()) or {}
    except Exception:
        raise web.Expired() from None


def status():
    with _lock:
        available = _available()
        connected = False
        message = _notice
        if not available:
            state = "unsupported"
            message = "需要 Windows 个人版及本机 Chrome 或 Edge。"
        elif _pending is not None:
            state = "connecting"
        else:
            try:
                record = _load()
                connected = bool(record.get("cookies"))
                state = "connected" if connected else "disconnected"
                if record.get("expired"):
                    state, message = "expired", str(web.Expired())
                elif message:
                    state = "error"
            except web.Expired as exc:
                state, message = "expired", str(exc)
        return dict(state=state, message=message, available=available, connected=connected)


def _connect(event):
    global _pending, _notice
    error = ""
    try:
        with web.window() as ctx:
            cookies = web.sign_in(ctx, event)
        with _lock:
            if _pending is event and not event.is_set():
                config_storage.write(_path(), {"cookies": cookies})
    except Unavailable as exc:
        error = str(exc)
    except Exception:
        error = "微信读书登录未完成，请检查网络、浏览器或重新扫码。"
    finally:
        with _lock:
            if _pending is event:
                _pending, _notice = None, error


def login():
    global _pending, _notice
    with _lock:
        if _available() and _pending is None:
            _pending, _notice = threading.Event(), ""
            threading.Thread(target=_connect, args=(_pending,), daemon=True).start()
        return status()


def cancel():
    global _pending, _notice
    with _lock:
        if _pending is not None:
            _pending.set()
        _pending, _notice = None, ""
        return status()


def logout():
    with _lock:
        cancel()
        config_storage.clear(_path())
        return status()


def _run(book_id=None, name="", *, selected=None):
    # Serialize browser work, but keep status and logout responsive during network I/O.
    with _sync:
        with _lock:
            if not _available():
                raise Unavailable("请安装 Chrome 或 Edge 后再试。")
            record = _load()
            cookies = record.get("cookies")
            if not cookies:
                raise web.Expired()
        try:
            with web.window(cookies=cookies) as ctx:
                if selected is not None:
                    result = web.read_selected(ctx, selected, record.get("links", {}))
                elif book_id is None:
                    _, channels = web.shelf(ctx)
                    result = [dict(id=key, name=label) for key, label in channels.items()]
                else:
                    cache = record.setdefault("links", {})
                    result, cache[book_id] = web.read_channel(ctx, book_id, name, cache.get(book_id, {}))
                record["cookies"] = web.session(ctx)
            with _lock:
                if _load().get("cookies") != cookies:
                    raise Unavailable("登录状态已更改，本次同步已取消。")
                config_storage.write(_path(), record)
            return result
        except web.Expired:
            with _lock:
                if _load().get("cookies") == cookies:
                    config_storage.write(_path(), {"expired": True})
            raise
        except Unavailable:
            raise
        except Exception:
            raise Unavailable(_GENERATED_ERROR) from None


def accounts():
    return _run()


def selected_texts(posts):
    return _run(selected=posts[:2]) if posts else {}


def articles(book_id, name):
    if not isinstance(book_id, str) or not web.BOOK.fullmatch(book_id):
        raise Unavailable("无效的微信读书公众号。")
    return _run(book_id, name)
