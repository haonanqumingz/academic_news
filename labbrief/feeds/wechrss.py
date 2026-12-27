"""Per-user WechRss integration (direct WeRead QR auth & MP article fetching).

Each member scans their own WeChat QR code on their own WeChat page. Credentials
are stored per user outside team.sqlite3 so database backups never export WeRead
tokens, and one member's credentials are never shared with or exposed to another.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from labbrief import store as s
from labbrief.feeds import sources

ROOT = s.ROOT
VENDOR_SRC = ROOT / "vendor" / "wechrss"
SRC = VENDOR_SRC if (VENDOR_SRC / "weread_auth.py").is_file() else (ROOT / "runtime" / "wechrss-src")

SHORT_PATH = re.compile(r"^/s/([A-Za-z0-9_-]{1,128})$")
BOOK_ID_RE = re.compile(r"^MP_WXS_(\d{5,20})$")

_import_lock = threading.Lock()
_managers_lock = threading.Lock()
_managers: dict[int, object] = {}
_user_locks_guard = threading.Lock()
_user_locks: dict[int, threading.Lock] = {}


class Unavailable(ValueError):
    pass


def _load_upstream():
    with _import_lock:
        src_str = str(SRC)
        if src_str not in sys.path:
            sys.path.insert(0, src_str)
        import article_identity
        import wechat_mp_fetcher
        import weread_auth

        return weread_auth, wechat_mp_fetcher, article_identity


def _user_lock(uid: int) -> threading.Lock:
    with _user_locks_guard:
        lock = _user_locks.get(uid)
        if lock is None:
            lock = threading.Lock()
            _user_locks[uid] = lock
        return lock


def enabled() -> bool:
    return (
        s.mode() == "team"
        and os.getenv("LAB_TEAM_PREVIEW") != "1"
        and (SRC / "weread_auth.py").is_file()
    )


def normalize(link: str) -> str:
    raw = str(link or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        raise ValueError("请粘贴有效的微信文章链接（https://mp.weixin.qq.com/s/…）或公众号 ID（MP_WXS_…）")
    if BOOK_ID_RE.fullmatch(raw):
        return raw
    parsed = urlsplit(raw)
    if (
        parsed.scheme not in ("http", "https")
        or (parsed.hostname or "").lower() != "mp.weixin.qq.com"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
    ):
        raise ValueError("仅支持 https://mp.weixin.qq.com/s/… 公众号文章链接")
    if SHORT_PATH.fullmatch(parsed.path):
        return f"https://mp.weixin.qq.com{parsed.path}"
    if parsed.path == "/s":
        qs = parse_qs(parsed.query)
        biz = (qs.get("__biz") or [""])[0].strip()
        if not biz:
            raise ValueError("该微信文章链接缺少 __biz 参数，请复制完整分享链接")
        kept = [("__biz", biz)]
        for key in ("mid", "idx", "sn"):
            val = (qs.get(key) or [""])[0].strip()
            if val:
                kept.append((key, val))
        return "https://mp.weixin.qq.com/s?" + urlencode(kept)
    raise ValueError("仅支持 https://mp.weixin.qq.com/s/… 或带 __biz 的公众号文章链接")


def _cred_dir() -> Path:
    return s.DATA / "wechrss"


def _cred_path(uid: int) -> Path:
    return _cred_dir() / f"user-{int(uid)}.json"


def load_credentials(uid: int):
    weread_auth, _, _ = _load_upstream()
    path = _cred_path(uid)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        creds = weread_auth.WeReadCredentials.from_mapping(data)
        creds.validate_basic()
        return creds
    except Exception:
        return None


def save_credentials(uid: int, creds) -> None:
    path = _cred_path(uid)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(creds.as_json(), ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def delete_credentials(uid: int) -> None:
    path = _cred_path(uid)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _account_label(creds) -> str:
    if not creds:
        return ""
    if creds.name:
        return creds.name
    if len(creds.vid) >= 4:
        return "微信读书 …" + creds.vid[-4:]
    return "微信读书账号"


def _auth_client():
    weread_auth, _, _ = _load_upstream()
    return weread_auth.WeReadAuthClient(timeout=25.0)


def _get_manager(uid: int, create: bool = False):
    weread_auth, _, _ = _load_upstream()
    with _managers_lock:
        mgr = _managers.get(uid)
        if mgr is None and create:
            mgr = weread_auth.LoginManager(
                _auth_client(),
                persist=lambda creds: save_credentials(uid, creds),
                deadline_seconds=300,
            )
            _managers[uid] = mgr
        return mgr


def status(uid: int) -> dict:
    if not enabled():
        return {
            "enabled": False,
            "loggedIn": False,
            "account": "",
            "updatedAt": 0,
            "login": {"status": "idle", "message": "", "qr": "", "expiresAt": 0},
        }
    creds = load_credentials(uid)
    mgr = _get_manager(uid, create=False)
    raw = mgr.status() if mgr else {}
    login_state = raw.get("status") or "idle"
    qr_uri = raw.get("qr", "") if login_state in ("waiting", "scanned") else ""
    return {
        "enabled": True,
        "loggedIn": creds is not None,
        "account": _account_label(creds),
        "updatedAt": int(creds.updatedAt or 0) if creds else 0,
        "login": {
            "status": login_state,
            "message": str(raw.get("message") or ""),
            "qr": qr_uri,
            "expiresAt": int(raw.get("expiresAt") or 0),
        },
    }


def start_login(uid: int) -> dict:
    if not enabled():
        raise ValueError("请在课题组正式版使用 WechRss 扫码登录")
    with s.db() as c:
        if not c.execute("SELECT 1 FROM users WHERE active AND id=?", (uid,)).fetchone():
            raise ValueError("账号不可用")
    mgr = _get_manager(uid, create=True)
    mgr.start()
    # Wait briefly so the initial response usually already contains the QR code.
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        st = mgr.status().get("status")
        if st != "requesting":
            break
        time.sleep(0.05)
    return status(uid)


def cancel_login(uid: int) -> dict:
    mgr = _get_manager(uid, create=False)
    if mgr is not None:
        mgr.cancel()
    return status(uid)


def logout(uid: int) -> dict:
    with _managers_lock:
        mgr = _managers.pop(uid, None)
    if mgr is not None:
        try:
            mgr.cancel()
        except Exception:
            pass
    delete_credentials(uid)
    try:
        with s.db() as c:
            c.execute("DELETE FROM wechrss_cache WHERE uid=?", (uid,))
    except Exception:
        pass
    return {"ok": True}


def _with_client(uid: int, fn):
    weread_auth, fetcher, _ = _load_upstream()
    creds = load_credentials(uid)
    if creds is None:
        raise Unavailable("请先在公众号页面扫码登录你自己的微信读书账号")

    def make_client(active_creds):
        return fetcher.WeReadMobileClient(
            active_creds.accessToken,
            active_creds.vid,
            timeout=20.0,
            min_interval=1.2,
            version_headers=weread_auth.WeReadAuthClient.version_headers(),
        )

    try:
        return fn(make_client(creds))
    except fetcher.AuthExpiredError:
        if not creds.can_refresh:
            raise Unavailable("你的微信读书登录已失效，请重新扫码登录") from None
        try:
            refreshed = _auth_client().refresh(creds)
            save_credentials(uid, refreshed)
        except Exception:
            raise Unavailable("你的微信读书登录已失效且自动续期失败，请重新扫码登录") from None
        try:
            return fn(make_client(refreshed))
        except fetcher.AuthExpiredError:
            raise Unavailable("你的微信读书登录已失效，请重新扫码登录") from None
        except fetcher.RiskControlError as exc:
            raise Unavailable(
                f"微信读书触发风控校验（{exc}）。请先在手机打开官方微信读书 App，等待几分钟后再点「同步」重试"
            ) from None
        except (fetcher.FetcherError, requests.RequestException) as exc:
            raise Unavailable(f"微信读书请求失败：{exc}") from exc
    except fetcher.RiskControlError as exc:
        raise Unavailable(
            f"微信读书触发风控校验（{exc}）。请先在手机打开官方微信读书 App，等待几分钟后再点「同步」重试"
        ) from None
    except (fetcher.FetcherError, requests.RequestException) as exc:
        raise Unavailable(f"微信读书请求失败：{exc}") from exc


def identify(uid: int, link: str) -> tuple[str, str]:
    _, fetcher, identity_mod = _load_upstream()
    if BOOK_ID_RE.fullmatch(link):
        book_id = fetcher.normalize_book_id(link)
        guessed_name = ""
    else:
        try:
            ident = identity_mod.resolve_article_identity(link, timeout=20.0, browser_fallback=False)
        except identity_mod.ArticleIdentityError as exc:
            raise Unavailable(f"未能从文章链接识别公众号：{exc}") from exc
        except requests.RequestException as exc:
            raise Unavailable("访问微信文章页面失败，请稍后重试或改用带 __biz 参数的链接") from exc
        book_id = ident.book_id
        guessed_name = ident.account_name

    # Avoid an extra /book/info WeRead request when the article HTML already gave us the account name.
    if guessed_name:
        return book_id, guessed_name[:100]

    info = _with_client(uid, lambda cli: cli.get_info(book_id))
    name = (
        str(info.get("title") or "").strip()
        or str(info.get("author") or "").strip()
        or book_id
    )
    return book_id, name[:100]


def subscribe(uid: int, link: str, topic: str) -> dict:
    from labbrief.feeds import wxfeeds

    link = normalize(link)
    if not enabled():
        raise ValueError("请在课题组正式版添加微信文章链接")
    with s.db() as c:
        if topic not in s.TOPICS or not s.enabled(c, topic):
            raise ValueError("请选择启用的板块")
        if not c.execute("SELECT 1 FROM users WHERE active AND id=?", (uid,)).fetchone():
            raise ValueError("账号不可用")

    with _user_lock(uid):
        if load_credentials(uid) is None:
            with s.db() as c:
                c.execute(
                    """INSERT INTO wechrss_pending(uid,link,topic) VALUES(?,?,?)
                    ON CONFLICT(uid,link) DO UPDATE SET topic=excluded.topic""",
                    (uid, link, topic),
                )
            return {"pending": True, "error": "请先在上方扫码登录你自己的微信读书账号"}

        with s.db() as c:
            known = c.execute(
                """SELECT f.book_id,f.name FROM wechrss_links l JOIN wechrss_feeds f ON l.feed=f.feed
                WHERE l.digest=?""",
                (s.sha(link),),
            ).fetchone()
        try:
            if known:
                book_id, name = known
            else:
                book_id, name = identify(uid, link)
            feed = "wechrss-" + book_id
            with s.db() as c:
                c.execute("BEGIN IMMEDIATE")
                if not c.execute("SELECT 1 FROM users WHERE active AND id=?", (uid,)).fetchone():
                    raise ValueError("账号不可用")
                c.execute(
                    """INSERT INTO wechrss_feeds(feed,book_id,name) VALUES(?,?,?)
                    ON CONFLICT(feed) DO UPDATE SET name=excluded.name""",
                    (feed, book_id, name),
                )
                c.execute("INSERT OR REPLACE INTO wechrss_links VALUES(?,?)", (s.sha(link), feed))
                c.execute(
                    """INSERT INTO wx_subs(uid,feed,name,topic) VALUES(?,?,?,?)
                    ON CONFLICT(uid,feed) DO UPDATE SET active=1,topic=excluded.topic,name=excluded.name""",
                    (uid, feed, name, topic),
                )
                c.execute("DELETE FROM wechrss_pending WHERE uid=? AND link=?", (uid, link))
        except Unavailable as exc:
            with s.db() as c:
                c.execute(
                    """INSERT INTO wechrss_pending(uid,link,topic) VALUES(?,?,?)
                    ON CONFLICT(uid,link) DO UPDATE SET topic=excluded.topic""",
                    (uid, link, topic),
                )
            return {"pending": True, "error": str(exc)}
    return {"feed": feed, "name": name, **wxfeeds.sync(feed, uid)}


def fetch(feed: str, uid: int) -> list[dict]:
    _, fetcher, _ = _load_upstream()
    with _user_lock(uid):
        with s.db() as c:
            row = c.execute("SELECT book_id FROM wechrss_feeds WHERE feed=?", (feed,)).fetchone()
            cached = c.execute(
                "SELECT checked,items FROM wechrss_cache WHERE uid=? AND feed=?", (uid, feed)
            ).fetchone()
        if not row:
            raise Unavailable("没有对应的 WechRss 公众号来源")
        book_id = row[0]
        if cached and cached[1] and 0 <= time.time() - int(cached[0] or 0) < 600:
            return json.loads(cached[1])

        def _pull(cli):
            articles = cli.get_articles(book_id, count=sources.WX_LIMIT, synckey=0)
            articles = sorted(articles, key=lambda x: int(x.publish_at or 0), reverse=True)[: sources.WX_LIMIT]
            rev_ids = [a.review_id for a in articles if a.review_id]
            cached_urls = {}
            if rev_ids:
                with s.db() as c:
                    marks = ",".join("?" * len(rev_ids))
                    cached_urls = {
                        r[0]: r[1]
                        for r in c.execute(f"SELECT review_id,url FROM wechrss_urls WHERE review_id IN ({marks})", rev_ids)
                    }
            new_urls = {}
            out = []
            stop_resolve = False
            for a in articles:
                url = (a.url or "").strip()
                needs_resolve = (not url) or fetcher.is_synthesized_article_url(url, a.original_id)
                if needs_resolve and a.review_id:
                    if a.review_id in cached_urls:
                        url = cached_urls[a.review_id]
                    elif not stop_resolve:
                        try:
                            resolved = cli.resolve_article_url(a.review_id)
                            if resolved:
                                url = resolved.strip()
                                new_urls[a.review_id] = url
                        except (fetcher.RiskControlError, fetcher.AuthExpiredError):
                            stop_resolve = True
                        except Exception:
                            pass
                out.append((a, url))
            if new_urls:
                with s.db() as c:
                    c.executemany(
                        "INSERT OR REPLACE INTO wechrss_urls(review_id,url) VALUES(?,?)",
                        list(new_urls.items()),
                    )
            return out

        pulled = _with_client(uid, _pull)
        rows = []
        seen_keys = set()
        for a, raw_url in pulled:
            try:
                url = normalize(raw_url) if raw_url else ""
            except ValueError:
                url = ""
            try:
                title = sources.plain(a.title)
                if not title:
                    continue
                dedupe_key = url or (f"rev:{a.review_id}" if a.review_id else title)
                if dedupe_key in seen_keys:
                    continue
                seen_keys.add(dedupe_key)
                pub_ts = int(a.publish_at or 0)
                published = (
                    dt.datetime.fromtimestamp(pub_ts, sources.CN)
                    if pub_ts > 0
                    else s.now()
                )
                excerpt = sources.plain(a.summary)[:400] if a.summary else ""
                cover = str(a.cover_url or "").strip()
                if cover.startswith("http://"):
                    cover = "https://" + cover[7:]
                rows.append(
                    dict(
                        title=title,
                        url=url,
                        image=cover if cover.startswith("https://") else "",
                        date=published.date().isoformat(),
                        published=published.isoformat(timespec="seconds"),
                        type="clue",
                        topic="paper",
                        excerpt=excerpt,
                        candidates=sources.dois(title + " " + excerpt),
                        evidence="WechRss 题录",
                    )
                )
            except (ValueError, TypeError, OverflowError, OSError):
                continue

        rows.sort(key=lambda r: r.get("published") or r["date"], reverse=True)
        rows = rows[: sources.WX_LIMIT]
        if not rows:
            raise Unavailable("WechRss 暂未返回有效文章，已保留历史记录")

        with s.db() as c:
            c.execute(
                """INSERT INTO wechrss_cache(uid,feed,checked,items) VALUES(?,?,?,?)
                ON CONFLICT(uid,feed) DO UPDATE SET checked=excluded.checked,items=excluded.items""",
                (uid, feed, int(time.time()), s.pack(rows)),
            )
            for item in rows:
                if item["url"]:
                    c.execute("INSERT OR IGNORE INTO wechrss_links VALUES(?,?)", (s.sha(item["url"]), feed))
        return rows
