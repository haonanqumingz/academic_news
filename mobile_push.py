"""Opt-in ServerChan Turbo delivery for the Windows personal edition."""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from http.client import HTTPSConnection
from threading import Lock
from urllib.parse import quote, urlencode

import labris
from labbrief import config_storage, store as s
from labbrief.notifications import mobile_digest, mobile_evidence, mobile_review

_SENDKEY = re.compile(r"SCT[A-Za-z0-9_-]{1,253}")
_PUBLIC_URL = re.compile(
    r"https://(?:arxiv\.org/abs/[0-9]{4}\.[0-9]{4,5}(?:v[0-9]+)?"
    r"|(?:www\.)?nature\.com/articles/[A-Za-z0-9-]+"
    r"|journals\.aps\.org/[a-z]+/abstract/10\.1103/[A-Za-z0-9.-]+)"
)
_RESULTS = {
    "accepted": "已由 Server酱受理，请在微信服务号确认收件。",
    "rejected": "被拒绝，请检查 SendKey、微信服务号绑定和发送额度。",
    "uncertain": "结果未知，请在微信核实。系统不会自动重发。",
}
_FORMATS = ("links", "digest", "review")
_review_lock = Lock()


def _path():
    path = config_storage.user_path("mobile_push", 1)
    if not s.PERSONAL or path.suffix != ".dpapi":
        raise ValueError("微信推送仅支持 Windows 个人版。")
    return path


def _preferences():
    try:
        cfg = config_storage.read(_path())
        if cfg and _SENDKEY.fullmatch(cfg["sendkey"]):
            # Existing encrypted profiles granted permission for titles and links only.
            mode = cfg.get("format")
            return cfg["sendkey"], cfg.get("enabled") is True, mode if mode in _FORMATS else "links"
    except Exception:
        # A missing Windows profile or damaged protected file must fail closed.
        pass
    return "", False, "links"


def _settings():
    return _preferences()[:2]


@contextmanager
def _history():
    try:
        with s.db() as c:
            # A NULL daily marker keeps explicit tests outside the unique daily claim.
            c.execute("""CREATE TABLE IF NOT EXISTS mobile_push_history(
                id INTEGER PRIMARY KEY, date TEXT NOT NULL, daily INTEGER, state TEXT NOT NULL,
                UNIQUE(date,daily))""")
            yield c
    except (sqlite3.Error, OSError, json.JSONDecodeError):
        raise ValueError("无法读写微信推送记录，请检查本地数据。") from None


def public_config():
    key, enabled, mode = _preferences()
    last = None
    if key:
        with _history() as c:
            row = c.execute(
                "SELECT date,daily,state FROM mobile_push_history ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row:
            day, daily, state = row
            message = ("晨报" if daily else "测试消息") + _RESULTS[state]
            last = dict(date=day, state=state, message=message)
    result = dict(configured=bool(key), enabled=enabled, last=last)
    if key:
        result["format"] = mode
    return result


def configure(sendkey: str, enabled: bool, mode="links"):
    path = _path()
    if not isinstance(sendkey, str) or not isinstance(enabled, bool) or mode not in _FORMATS:
        raise ValueError("微信推送配置格式不正确。")
    key = sendkey.strip() or _settings()[0]
    if not key and not enabled:
        return public_config()
    if not _SENDKEY.fullmatch(key):
        raise ValueError("请填写 Server酱 Turbo 的 SendKey（以 SCT 开头）。")
    try:
        config_storage.write(path, {"sendkey": key, "enabled": enabled, "format": mode})
    except OSError:
        raise ValueError("微信推送配置保存失败，请检查文件权限。") from None
    return public_config()


def clear():
    # Keep the daily claim even if a key is removed and added again.
    config_storage.clear(_path())
    return public_config()


def _link(item):
    doi = item.get("doi") or ""
    if labris.DOI.fullmatch(doi) and labris.dois(doi) == [doi.lower()]:
        return "https://doi.org/" + quote(doi, safe="/")
    url = item.get("url") or ""
    return url if _PUBLIC_URL.fullmatch(url) else ""


def _papers(c, day, key):
    row = c.execute(
        "SELECT entries FROM editions WHERE uid=1 AND kind='daily' AND period=?", (day,)
    ).fetchone()
    if not row:
        raise ValueError("今天还没有生成个人晨报。")
    papers = mobile_evidence.public_papers(c, json.loads(row[0]), key, _link)
    if not papers:
        raise ValueError("今天的晨报没有带公开来源的可推送论文。")
    return papers


def _post(key, title, body):
    # SendKey is part of the request path. No URL logging, proxy discovery,
    # automatic redirects or retries. Never relay a response body or exception.
    data = urlencode({"title": title, "desp": body, "channel": "9"}).encode("ascii")
    try:
        with closing(HTTPSConnection("sctapi.ftqq.com", timeout=10)) as conn:
            conn.set_debuglevel(0)
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            conn.request("POST", f"/{key}.send", data, headers)
            response = conn.getresponse()
            if response.status != 200:
                return "rejected" if 300 <= response.status < 500 else "uncertain"
            result = json.loads(response.read(65536))
            code = result.get("code")
            if type(code) is not int:
                return "uncertain"
            return "accepted" if code == 0 else "rejected"
    except Exception:
        return "uncertain"


def _send(*, daily, auto_date=None):
    prefs = _preferences()
    key, enabled, mode = prefs
    day = s.now().date().isoformat()
    if auto_date is not None and (not enabled or day != auto_date):
        return
    if not key:
        raise ValueError("请先保存 Server酱 Turbo 的 SendKey。")
    if daily and not enabled:
        raise ValueError("请先启用微信晨报推送。")

    if daily and mode == "review":
        # Manual and scheduled sends can race. Never hold SQLite open across model I/O.
        with _review_lock:
            with _history() as c:
                if c.execute("SELECT 1 FROM mobile_push_history WHERE date=? AND daily=1", (day,)).fetchone():
                    raise ValueError("今天的晨报已经尝试推送，请在微信核实，避免重复发送。")
                papers = _papers(c, day, key)
            _check_authorization(day, prefs)
            guide = mobile_review.review(papers)
            attempt, title, body = _claim(day, prefs, daily, papers, guide)
    else:
        attempt, title, body = _claim(day, prefs, daily)
    state = _post(key, title, body)
    with _history() as c:
        c.execute("UPDATE mobile_push_history SET state=? WHERE id=?", (state, attempt))
    return public_config()


def _check_authorization(day, prefs):
    if s.now().date().isoformat() != day or _preferences() != prefs:
        raise ValueError("日期或微信推送配置已改变，请重新确认。")


def _claim(day, prefs, daily, reviewed=None, guide=None):
    key, _, mode = prefs
    with _history() as c:
        c.execute("BEGIN IMMEDIATE")
        if daily:
            # A paper may have been dismissed, read or made private during the review.
            papers = _papers(c, day, key)
            title, body = mobile_digest.render(day, papers, mode, guide if papers == reviewed else None)
        else:
            title, body = "研讯 · 推送测试", "微信服务号推送测试。"
        if not body or key.casefold() in (title + body).casefold():
            raise ValueError("没有可安全推送的内容。")
        _check_authorization(day, prefs)
        # Commit before the only POST. A timeout must never cause an automatic retry.
        claim = c.execute(
            "INSERT OR IGNORE INTO mobile_push_history(date,daily,state) VALUES(?,?,'uncertain')",
            (day, 1 if daily else None),
        )
        if not claim.rowcount:
            raise ValueError("今天的晨报已经尝试推送，请在微信核实，避免重复发送。")
        return claim.lastrowid, title, body


def test():
    return _send(daily=False)


def push_today():
    return _send(daily=True)


def auto_daily(day):
    """Called off the event loop, only after a newly created daily edition commits."""
    try:
        _send(daily=True, auto_date=day)
    except ValueError:
        # No eligible paper, duplicate attempt or storage unavailable. Never replay.
        return
