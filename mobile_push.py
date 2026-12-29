"""Opt-in ServerChan Turbo delivery for the Windows personal edition."""

import datetime as dt
import json
import os
import re
import shutil
import sqlite3
from contextlib import closing, contextmanager
from http.client import HTTPSConnection
from ssl import SSLError
from pathlib import Path
from threading import Lock
from time import sleep
from urllib.parse import quote, urlencode

import labris
from labbrief import config_storage, editions, store as s
from labbrief.feeds import github_digest
from labbrief.notifications import daily_guides, mobile_digest, mobile_evidence, mobile_review, post_guides

_SENDKEY = re.compile(r"SCT[A-Za-z0-9_-]{1,253}")
_PUBLIC_URL = re.compile(
    r"https://(?:arxiv\.org/abs/[0-9]{4}\.[0-9]{4,5}(?:v[0-9]+)?"
    r"|(?:www\.)?nature\.com/articles/[A-Za-z0-9-]+"
    r"|journals\.aps\.org/[a-z]+/abstract/10\.1103/[A-Za-z0-9.-]+)"
)
_RESULTS = {
    "accepted": "已由 Server酱受理，请在微信服务号确认收件。",
    "rejected": "未发出或被拒绝，请检查网络、SendKey、微信服务号绑定和发送额度。",
    "uncertain": "结果未知，请在微信核实。系统不会自动重发。",
}
_FORMATS = ("links", "digest", "review", "deepseek")
_review_lock = Lock()
_weekly_lock = Lock()
_automatic_batch = set()
_translating = None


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


def _posts_enabled(*, subscriptions=False):
    # Existing profiles only opted into built-in public posts.
    try:
        cfg = config_storage.read(_path()) or {}
        return cfg.get("wechatPosts") is True and (not subscriptions or cfg.get("wechatSubscriptions") is True)
    except Exception:
        return False


def _guides_enabled():
    try:
        cfg = config_storage.read(_path()) or {}
        return (cfg.get("enabled") is True and cfg.get("format") == "deepseek"
                and cfg.get("wechatPosts") is True and cfg.get("wechatGuides") is True)
    except Exception:
        return False


@contextmanager
def _history():
    try:
        with s.db() as c:
            yield c
    except (sqlite3.Error, OSError, json.JSONDecodeError):
        raise ValueError("无法读写微信推送记录，请检查本地数据。") from None


def public_config():
    key, enabled, mode = _preferences()
    result = dict(configured=bool(key), enabled=enabled, last=None)
    if not key:
        return result
    result["format"] = mode
    result["wechatPosts"] = _posts_enabled()
    result["wechatGuides"] = _guides_enabled()
    result["wechatSubscriptions"] = _posts_enabled(subscriptions=True)
    if mode == "deepseek":
        harness = Path(os.environ.get("APPDATA", "")) / "npm/node_modules/@deepseek-ai/dsh/package.json"
        ready = shutil.which("node.exe", path=os.environ.get("PATH", "")) and harness.is_file()
        result["modelStatus"] = ("已找到 Node.js 和 Harness，登录与额度在生成时验证" if ready
                                 else "缺少 Node.js 或 Harness，将使用本地导读")
    with _history() as c:
        latest = c.execute("SELECT date,daily,state FROM mobile_push_history ORDER BY id DESC LIMIT 1").fetchone()
        daily = c.execute("SELECT date,daily,state FROM mobile_push_history WHERE daily=1 ORDER BY id DESC LIMIT 1").fetchone()
        pending = c.execute("SELECT * FROM mobile_outbox ORDER BY date DESC LIMIT 1").fetchone()

    def status(row):
        day, is_daily, state = row
        message = ("晨报" if is_daily else "测试消息") + _RESULTS[state]
        if is_daily and pending and day == pending["date"] and pending["detail"]:
            message += pending["detail"]
        return dict(date=day, state=state, message=message)

    if latest:
        result["last"] = status(latest)
    if daily:
        result["dailyStatus"] = status(daily)
    if pending and (not daily or pending["date"] > daily["date"]):
        day, due = pending["date"], pending["due"]
        if day != s.now().date().isoformat() or pending["authorization"] != _authorization(day, (key, enabled, mode)):
            due = ""
        if due:
            message = "晨报正在准备" if not pending["failures"] else "晨报未发出，预计 " + due[11:16] + " 重试"
        else:
            message = pending["detail"] or "晨报未发出，请检查网络或推送配置。"
        current = dict(date=day, state="pending" if due else "rejected", message=message)
        result["dailyStatus"] = current
        if not latest or latest["daily"] or latest["date"] < day:
            result["last"] = current
    return result


def _cancel_pending(c):
    c.execute("""DELETE FROM mobile_outbox WHERE NOT EXISTS (
                 SELECT 1 FROM mobile_push_history h WHERE h.date=mobile_outbox.date AND h.daily=1)""")


def configure(sendkey: str, enabled: bool, mode="links", wechat_posts=False, wechat_subscriptions=False,
              wechat_guides=False):
    path = _path()
    if (not isinstance(sendkey, str) or not isinstance(enabled, bool) or mode not in _FORMATS
            or not isinstance(wechat_posts, bool) or not isinstance(wechat_subscriptions, bool)
            or not isinstance(wechat_guides, bool)
            or (wechat_guides and not (enabled and mode == "deepseek" and wechat_posts))
            or (wechat_subscriptions and not wechat_posts)):
        raise ValueError("微信推送配置格式不正确。")
    key = sendkey.strip() or _settings()[0]
    if not key and not enabled:
        return public_config()
    if not _SENDKEY.fullmatch(key):
        raise ValueError("请填写 Server酱 Turbo 的 SendKey（以 SCT 开头）。")
    with _history() as c:
        if _preferences() != (key, enabled, mode):
            _cancel_pending(c)
        config_storage.write(path, {"sendkey": key, "enabled": enabled, "format": mode,
                                    "wechatPosts": wechat_posts, "wechatSubscriptions": wechat_subscriptions,
                                    **({"wechatGuides": True} if wechat_guides else {})})
    return public_config()


def clear():
    # Keep the daily claim even if a key is removed and added again.
    with _history() as c:
        _cancel_pending(c)
        config_storage.clear(_path())
    return public_config()


def _link(item):
    doi = item.get("doi") or ""
    if labris.DOI.fullmatch(doi) and labris.dois(doi) == [doi.lower()]:
        return "https://doi.org/" + quote(doi, safe="/")
    url = item.get("url") or ""
    return url if _PUBLIC_URL.fullmatch(url) else ""


def github_pending(c, day):
    """An optional source failure must never prevent the paper digest."""
    try:
        return github_digest.has_mobile(c, day)
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        return False


def _papers(c, day, key, *, automatic=False):
    row = c.execute(
        "SELECT entries FROM editions WHERE uid=1 AND kind='daily' AND period=?", (day,)
    ).fetchone()
    papers = mobile_evidence.public_papers(c, json.loads(row[0]), key, _link, recheck=automatic) if row else []
    if automatic and not papers and github_pending(c, day):
        return []
    if not row:
        raise ValueError("今天还没有生成个人晨报。")
    if not papers:
        raise ValueError("今天的晨报没有带公开来源的可推送论文。")
    return papers


def _response_state(response):
    if response.status != 200:
        return "rejected" if 300 <= response.status < 500 else "uncertain"
    code = json.loads(response.read(65536)).get("code")
    if type(code) is not int:
        return "uncertain"
    return "accepted" if code == 0 else "rejected"


def _post(key, title, body, *, before_send=None):
    # SendKey is in the path. Keep direct HTTPS, no redirects or URL logging.
    state = "rejected"
    try:
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        for delay in (0, 2, 8):
            if delay:
                sleep(delay)
            with closing(HTTPSConnection("sctapi.ftqq.com", timeout=10)) as conn:
                conn.set_debuglevel(0)
                try:
                    conn.connect()
                except (SSLError, PermissionError):
                    break
                except OSError:
                    # Network may still be coming up after wake. No HTTP bytes sent yet.
                    if delay == 8:
                        return "offline"
                    continue
                if before_send is not None:
                    prepared = before_send()
                    if prepared is not None:
                        title, body = prepared
                data = urlencode({"title": title, "desp": body, "channel": "9"}).encode("ascii")
                # Even a failed request() can have sent the body. Never replay it.
                state = "uncertain"
                conn.request("POST", f"/{key}.send", data, headers)
                state = _response_state(conn.getresponse())
                break
    except Exception:
        # Exceptions and response bodies can contain the key.
        pass
    return state


def _authorization(day, prefs):
    # Match a queued delivery to the original account and format without storing its key.
    return s.sha(s.pack([day, *prefs]))


def queue_daily(c, day):
    """Called inside the transaction which creates this personal edition."""
    prefs = _preferences()
    if not s.PERSONAL or not prefs[0] or not prefs[1] or day != s.now().date().isoformat():
        return
    c.execute("DELETE FROM mobile_outbox WHERE date<?", (day,))
    c.execute("""INSERT OR IGNORE INTO mobile_outbox(date,authorization,due)
                 SELECT ?,?,? WHERE NOT EXISTS (
                     SELECT 1 FROM mobile_push_history WHERE date=? AND daily=1)""",
              (day, _authorization(day, prefs), s.stamp(), day))


def _check_authorization(day, prefs):
    if s.now().date().isoformat() != day or _preferences() != prefs:
        raise ValueError("日期或微信推送配置已改变，请重新确认。")


def _subscribed(c):
    rules = s.rules(c, 1)
    return rules["daily"] and rules["topics"]["paper"]["enabled"] and s.enabled(c, "paper")


def _deepseek_notes(missing, saved):
    notes = dict(saved)
    if missing:
        result = mobile_review.review(missing, deepseek=True)
        for doc, note in result.get("papers", {}).items():
            notes[doc] = {**saved.get(doc, {}), **note}
    return notes


def _library_papers(c, items):
    return mobile_evidence.public_papers(c, items, _preferences()[0], _link, include_read=True)


def auto_guide_status(c):
    config = c.execute("SELECT enabled,revision FROM library_auto WHERE id=1").fetchone()
    enabled = bool(config and config[0])
    pending = failed = 0
    if enabled:
        for content, state in c.execute("SELECT content,state FROM library_jobs"):
            if state == "waiting":
                pending += 1
            elif content not in _automatic_batch:
                failed += 1
    return dict(enabled=enabled, pending=pending, running=enabled and bool(_automatic_batch),
                failed=failed, revision=config[1] if config else 0)


def configure_auto_guides(enabled):
    if not s.PERSONAL or type(enabled) is not bool:
        raise ValueError("仅限个人版设置自动导读。")
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        previous = auto_guide_status(c)
        if enabled == previous["enabled"]:
            return previous
        if enabled:
            # Reindex previously verified translations before metadata changes.
            papers = _library_papers(c, s.visible(c, 1).values())
            daily_guides.save(c, None, papers, daily_guides.load(c, None, papers))
        c.execute("DELETE FROM library_jobs WHERE state='waiting'")
        c.execute("""INSERT OR REPLACE INTO library_auto VALUES(
                     1,?,(SELECT coalesce(max(id),0) FROM docs),?)""", (enabled, previous["revision"] + 1))
        return auto_guide_status(c)


def _relevant_papers(c, ids):
    from labbrief.recommendations import editor, research_projects

    docs = s.visible(c, 1)
    candidates = {doc: docs[doc] for doc in ids if doc in docs and s.reading_paper(docs[doc])}
    prefs, active = s.rules(c, 1), s.modules(c)
    focused = research_projects.Groups(c, candidates).focused
    selected = [item for doc, item in candidates.items()
                if editor.match(item, prefs, active, project=doc in focused)[0]]
    return mobile_evidence.public_papers(c, selected, _preferences()[0], _link, recheck=True, limit=False)


def _claim_library_batch(c):
    c.execute("BEGIN IMMEDIATE")
    config = c.execute("SELECT last_doc,revision FROM library_auto WHERE id=1 AND enabled").fetchone()
    if not config or not c.execute("SELECT 1 FROM users WHERE id=1 AND active").fetchone():
        return [], None
    queued = [row[0] for row in c.execute("SELECT doc FROM library_jobs WHERE state='waiting' ORDER BY doc")]
    new = [r[0] for r in c.execute("SELECT id FROM docs WHERE id>? ORDER BY id", (config[0],))]
    if not new and not queued:
        return [], None
    # Let the morning edition claim its papers first. A model request can take
    # up to 120 seconds, and the shared lock must be free at delivery time.
    now = s.now()
    scheduled = dt.datetime.combine(now.date(), dt.time.fromisoformat(s.rules(c, 1)["time"]), tzinfo=now.tzinfo)
    if ((scheduled - now.replace(second=0, microsecond=0)) % dt.timedelta(days=1) <= dt.timedelta(minutes=3)
            or c.execute("SELECT 1 FROM mobile_outbox WHERE date=? AND due<>''", (now.date().isoformat(),)).fetchone()):
        return [], None
    papers = _relevant_papers(c, [*queued, *new])
    saved = daily_guides.load(c, None, papers)
    c.execute("DELETE FROM library_jobs WHERE state='waiting'")
    if new:
        c.execute("UPDATE library_auto SET last_doc=? WHERE id=1", (new[-1],))
    batch = []
    for paper in papers:
        if paper["id"] in saved:
            continue
        state = "attempted" if len(batch) < 5 else "waiting"
        key = daily_guides.content_key(paper)
        inserted = c.execute("""INSERT OR IGNORE INTO library_jobs
                                SELECT ?,?,? WHERE NOT EXISTS(SELECT 1 FROM guide_history WHERE content=?)""",
                             (key, paper["id"], state, key))
        if inserted.rowcount and state == "attempted":
            batch.append(paper)
    return batch, config[1]


def auto_library():
    """Process one paid batch off the UI thread. Never automatically replay an attempt."""
    from labbrief.recommendations import editor

    if not s.PERSONAL or editor.lock.locked() or _review_lock.locked():
        return
    # Do not compete for the morning lock when automation is off or idle.
    with s.db() as c:
        if not c.execute("""SELECT 1 FROM library_auto WHERE enabled AND
                            (last_doc < (SELECT max(id) FROM docs)
                             OR EXISTS(SELECT 1 FROM library_jobs WHERE state='waiting'))""").fetchone():
            return
    if not _review_lock.acquire(blocking=False):
        return
    try:
        with s.db() as c:
            papers, revision = _claim_library_batch(c)
            _automatic_batch.update(daily_guides.content_key(p) for p in papers)
        if not papers:
            return
        # The claim is durable even if the app stops or the model times out.
        result = mobile_review.review(papers, deepseek=True, public_only=True)
        with s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("""SELECT 1 FROM library_auto WHERE enabled AND revision=? AND
                             EXISTS(SELECT 1 FROM users WHERE id=1 AND active)""", (revision,)).fetchone():
                return
            current = _relevant_papers(c, [p["id"] for p in papers])
            unchanged = [p for p in papers if p in current]
            notes = result.get("papers", {})
            daily_guides.save(c, None, unchanged, notes)
            for paper in unchanged:
                note = notes.get(paper["id"], {})
                if note.get("heading") and paper["abstract"] and not note.get("abstract_zh"):
                    c.execute("INSERT OR REPLACE INTO library_jobs VALUES(?,?,'partial')",
                              (daily_guides.content_key(paper), paper["id"]))
            c.execute("UPDATE library_auto SET revision=revision+1 WHERE id=1")
    finally:
        _automatic_batch.clear()
        _review_lock.release()


def _library_result(c, papers):
    notes = daily_guides.load(c, None, papers)
    guides, remaining = {}, []
    for paper in papers:
        doc = paper["id"]
        note = notes.get(doc)
        if note:
            guides[doc] = dict(note, original=paper["abstract"])
        if not note or (paper["abstract"] and not note.get("abstract_zh")):
            remaining.append(doc)
    return dict(guides=guides, remaining=remaining)


def library_guides(c, docs):
    """Attach verified local notes only. Opening/searching the library never bills."""
    if not s.PERSONAL:
        return
    result = _library_result(c, _library_papers(c, docs.values()))
    for doc, guide in result["guides"].items():
        docs[doc]["libraryGuide"] = guide
    for doc in result["remaining"]:
        docs[doc]["canTranslateLibrary"] = True


def translate_library(ids):
    """Explicit personal action. Do not edit editions, reading state or delivery."""
    if not s.PERSONAL or not 1 <= len(ids) <= 5 or len(ids) != len(set(ids)):
        raise ValueError("请选择 1 至 5 篇不同的公开论文。")
    if not _review_lock.acquire(blocking=False):
        raise ValueError("正在生成中文导读，请稍后再试。")

    def selected(c):
        docs = s.visible(c, 1)
        return _library_papers(c, [docs[doc] for doc in ids if doc in docs])

    try:
        with s.db() as c:
            papers = selected(c)
            if len(papers) != len(ids):
                raise ValueError("部分论文没有可用的公开题录或已被移除，请刷新文献库。")
            saved = daily_guides.load(c, None, papers)
            missing = daily_guides.missing(papers, saved)
            if not missing:
                return _library_result(c, papers)
        generated = mobile_review.review(missing, deepseek=True, public_only=True).get("papers", {})
        with s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            current = selected(c)
            unchanged = [p for p in missing if p in current]
            notes = {p["id"]: {**saved.get(p["id"], {}), **generated[p["id"]]}
                     for p in unchanged if p["id"] in generated}
            if not notes:
                raise ValueError("未取得可用译文，请核对公开题录和 DeepSeek 登录状态。已保留现有导读。")
            daily_guides.save(c, None, unchanged, notes)
            return _library_result(c, current)
    finally:
        _review_lock.release()


def desktop_edition(c, uid, day, kind, docs=None):
    issue = editions.read(c, uid, day, kind, docs)
    if not s.PERSONAL or uid != 1 or kind != "daily":
        return issue
    entries = issue["entries"]
    key, enabled, mode = prefs = _preferences()
    public = mobile_evidence.public_papers(c, entries, key, _link, include_read=True)
    notes = daily_guides.load(c, day, public)
    originals = {p["id"]: p["abstract"] for p in public}
    for entry in entries:
        if entry["id"] in notes:
            entry["guide"] = dict(notes[entry["id"]], original=originals[entry["id"]])
    eligible = mobile_evidence.public_papers(c, entries, key, _link)
    missing = daily_guides.missing(eligible, notes)
    pending = _translating == day
    if missing and enabled and mode in ("review", "deepseek") and day == s.now().date().isoformat():
        pending = pending or bool(c.execute(
            """SELECT 1 FROM mobile_outbox WHERE date=? AND authorization=? AND due!=''
               AND failures=0 AND cache IS NULL AND due BETWEEN ? AND ?""",
            (day, _authorization(day, prefs), (s.now() - dt.timedelta(minutes=3)).isoformat(), s.stamp())
        ).fetchone())
    issue.update(guidePending=pending, canTranslate=bool(missing) and not pending)
    return issue


def translate_edition(day):
    """Explicit desktop request. Never claim, schedule or post a mobile message."""
    global _translating
    if not s.PERSONAL:
        raise ValueError("仅限个人版晨报。")
    if not _review_lock.acquire(blocking=False):
        raise ValueError("正在处理晨报，请稍后再试。")
    try:
        _translating = day
        key = _preferences()[0]
        with s.db() as c:
            issue = editions.read(c, 1, day, "daily")
            papers = mobile_evidence.public_papers(c, issue["entries"], key, _link)
            saved = daily_guides.load(c, day, papers)
            missing = daily_guides.missing(papers, saved)
        if not missing:
            return
        notes = _deepseek_notes(missing, saved)
        if notes == saved:
            raise ValueError("未取得新的有效译文，请检查本机 DeepSeek 登录和网络。已有内容已保留。")
        with s.db() as c:
            issue = editions.read(c, 1, day, "daily")
            current = mobile_evidence.public_papers(c, issue["entries"], _preferences()[0], _link)
            daily_guides.save(c, day, [p for p in missing if p in current], notes)
    finally:
        _translating = None
        _review_lock.release()


def _prepare(day, prefs, manual):
    global _translating
    key, _, mode = prefs
    token = _authorization(day, prefs)
    with _history() as c:
        c.execute("BEGIN IMMEDIATE")
        _check_authorization(day, prefs)
        if c.execute("SELECT 1 FROM mobile_push_history WHERE date=? AND daily=1", (day,)).fetchone():
            raise ValueError("今天的晨报已经尝试推送，请在微信核实，避免重复发送。")
        row = c.execute("SELECT * FROM mobile_outbox WHERE date=?", (day,)).fetchone()
        if not manual and (not row or row["authorization"] != token or not row["due"]
                           or row["due"] > s.stamp()):
            return None
        try:
            if not manual and not _subscribed(c):
                _cancel_pending(c)
                return None
            papers = _papers(c, day, key, automatic=not manual)
        except ValueError:
            if manual:
                raise
            c.execute("""UPDATE mobile_outbox SET due='',cache=NULL,detail='当日没有可推送的公开论文。'
                         WHERE date=?""", (day,))
            return None
        if row and row["authorization"] != token:
            c.execute("DELETE FROM mobile_outbox WHERE date=?", (day,))
            row = None
        if not row:
            queue_daily(c, day)
        if not papers or mode not in ("review", "deepseek"):
            return {}
        if row and row["cache"] is not None:
            return json.loads(row["cache"])
        # Record model start before I/O. A crash here resumes with local text, without
        # repeating a possibly billed request. No DB lock is held during inference.
        saved = daily_guides.load(c, day, papers) if mode == "deepseek" else {}
        if mode == "deepseek":
            attempted = {r[0] for r in c.execute("SELECT content FROM library_jobs WHERE state!='waiting'")}
            missing = [p for p in papers if p["id"] not in saved
                       and daily_guides.content_key(p) not in attempted][:5]
            if c.execute("SELECT 1 FROM library_auto WHERE enabled").fetchone():
                c.executemany("INSERT OR REPLACE INTO library_jobs VALUES(?,?,'attempted')",
                              [(daily_guides.content_key(p), p["id"]) for p in missing])
        c.execute("UPDATE mobile_outbox SET cache='{}' WHERE date=?", (day,))

    _check_authorization(day, prefs)
    _translating = day
    try:
        if mode == "deepseek":
            # Even a partial desktop translation is a billed result. Only an
            # explicit desktop request may ask for that abstract again.
            guide = {"papers": _deepseek_notes(missing, saved)}
        else:
            guide = mobile_review.review(papers)
        cache = {"source": {str(p["id"]): s.sha(s.pack(p)) for p in papers}, "guide": guide}
        _check_authorization(day, prefs)
        with _history() as c:
            if c.execute("UPDATE mobile_outbox SET cache=? WHERE date=? AND authorization=?",
                         (s.pack(cache), day, token)).rowcount:
                daily_guides.save(c, day, papers, guide.get("papers", {}))
        return cache
    finally:
        _translating = None


def _render(day, papers, mode, cache):
    # Filter individual notes, including changed metadata and private/dismissed rows.
    saved = cache.get("guide", {})
    originals = cache.get("source", {})
    rows = saved.get("papers", {})
    kept = {}
    for paper in papers:
        doc = paper["id"]
        if originals.get(str(doc)) == s.sha(s.pack(paper)):
            note = rows.get(doc) or rows.get(str(doc))
            if note:
                kept[doc] = note
    same = list(originals) == [str(p["id"]) for p in papers] and all(
        originals[str(p["id"])] == s.sha(s.pack(p)) for p in papers)
    guide = dict(saved, papers=kept) if same else {"papers": kept}
    display = "review" if mode == "deepseek" else mode
    title, body = mobile_digest.render(day, papers, display, guide)
    detail = ""
    if display == "review":
        translated = body.count("**摘要译文")
        detail = f"摘要译文 {translated}/{len(papers)} 篇"
        if not kept:
            detail += "，本期使用本地导读"
        elif translated < len(papers):
            detail += "，其余见题录或原文"
    return title, body, detail


def _post_words(c):
    rule = s.rules(c, 1)["topics"]["paper"]
    return rule["any"] + rule["must"]


def _prepare_post_guides(day, prefs, manual):
    key, enabled, mode = prefs
    if not enabled or mode != "deepseek" or not _guides_enabled():
        return

    def selected(c):
        _check_authorization(day, prefs)
        if (not _guides_enabled() or (not manual and not _subscribed(c))
                or not _papers(c, day, key, automatic=not manual)):
            return [], []
        posts = mobile_evidence.public_posts(c, day, key, subscriptions=_posts_enabled(subscriptions=True),
                                             for_guides=True)
        return posts, _post_words(c)

    try:
        post_guides.generate(selected, key)
    except Exception as exc:
        # The optional supplement must not block delivery or log account data.
        mobile_review.log.warning("Post selection unavailable (%s)", type(exc).__name__)


def _claim(day, prefs, cache, manual):
    """Re-read eligible papers after connecting, and commit before the first POST byte."""
    key, _, mode = prefs
    with _history() as c:
        c.execute("BEGIN IMMEDIATE")
        _check_authorization(day, prefs)
        if not manual and not _subscribed(c):
            raise ValueError("每日论文订阅已暂停。")
        papers = _papers(c, day, key, automatic=not manual)
        title, body, detail = _render(day, papers, mode, cache) if papers else ("", "", "")
        supplements = []
        if body and _posts_enabled():
            posts = mobile_evidence.public_posts(c, day, key, subscriptions=_posts_enabled(subscriptions=True))
            if mode == "deepseek" and _guides_enabled():
                posts = post_guides.attach(c, posts, _post_words(c), key)
            body, added = mobile_digest.append_posts(body, posts)
            if added:
                supplements.append(f"推文 {added} 篇")
                detail += f" 公众号精选 {added} 篇"
        if not manual:
            # De-duplication state belongs to this claim. If the optional
            # supplement fails, undo its changes and keep the paper message.
            c.execute("SAVEPOINT github_supplement")
            try:
                draft, count = github_digest.append_mobile(c, day, body)
                if count:
                    if (not draft or not draft.startswith(body) or len(draft.encode()) > mobile_digest.MAX_BYTES
                            or key.casefold() in draft.casefold()):
                        raise ValueError("GitHub 附录不可用。")
                    body = draft
                    supplements.append(f"GitHub {count} 项")
                    detail += f" GitHub {count} 项"
            except Exception:
                c.execute("ROLLBACK TO github_supplement")
            finally:
                c.execute("RELEASE github_supplement")
        if supplements:
            # ServerChan truncates notification titles beyond 32 characters.
            title = " · ".join([title or f"研讯 · {day}", *supplements])
            if len(title) > 32:
                title = " ".join([f"研讯 {day[5:]} 论文晨报", *supplements])
        if not body or key.casefold() in (title + body).casefold():
            raise ValueError("没有可安全推送的内容。")
        if not c.execute("""UPDATE mobile_outbox SET due='',cache=NULL,detail=?
                         WHERE date=? AND authorization=?""",
                         (detail, day, _authorization(day, prefs))).rowcount:
            raise ValueError("推送配置已改变。")
        _check_authorization(day, prefs)
        claim = c.execute("INSERT OR IGNORE INTO mobile_push_history(date,daily,state) VALUES(?,1,'uncertain')",
                          (day,))
        if not claim.rowcount:
            raise ValueError("今天的晨报已经尝试推送，请在微信核实，避免重复发送。")
        return claim.lastrowid, title, body


def _defer(day, prefs, offline):
    with _history() as c:
        row = c.execute("SELECT failures FROM mobile_outbox WHERE date=? AND authorization=?",
                        (day, _authorization(day, prefs))).fetchone()
        if not row:
            return
        due = ""
        now = s.now()
        if offline and row[0] < 3 and _preferences() == prefs:
            retry = now.replace(second=0, microsecond=0) + dt.timedelta(minutes=(15, 15, 30)[row[0]])
            if retry.date().isoformat() == day:
                due = retry.isoformat(timespec="seconds")
        c.execute("UPDATE mobile_outbox SET due=?,failures=failures+1 WHERE date=?", (due, day))


def _send(*, daily, auto_date=None):
    prefs = _preferences()
    key, enabled, _ = prefs
    day = s.now().date().isoformat()
    if auto_date is not None and (not enabled or day != auto_date):
        return
    if not key:
        raise ValueError("请先保存 Server酱 Turbo 的 SendKey。")
    if daily and not enabled:
        raise ValueError("请先启用微信晨报推送。")

    if daily:
        with _review_lock:
            cache = _prepare(day, prefs, manual=auto_date is None)
            if cache is None:
                return
            _prepare_post_guides(day, prefs, manual=auto_date is None)
            attempt = None

            def claim():
                nonlocal attempt
                attempt, title, body = _claim(day, prefs, cache, manual=auto_date is None)
                return title, body

            state = _post(key, "", "", before_send=claim)
            if attempt is None:
                _defer(day, prefs, state == "offline")
                return public_config()
    else:
        with _history() as c:
            attempt = c.execute("INSERT INTO mobile_push_history(date,state) VALUES(?,'uncertain')",
                                (day,)).lastrowid
        state = _post(key, "研讯 · 推送测试", "微信服务号推送测试。",
                      before_send=lambda: _check_authorization(day, prefs))
    with _history() as c:
        c.execute("UPDATE mobile_push_history SET state=? WHERE id=?",
                  ("rejected" if state == "offline" else state, attempt))
    return public_config()


def test():
    return _send(daily=False)


def push_today():
    return _send(daily=True)


def auto_daily(day):
    """Process only the current day's durable opt-in, never an arbitrary archive."""
    try:
        _send(daily=True, auto_date=day)
    except ValueError:
        return


def auto_weekly(at):
    """One separate GitHub report per week, independent of the paper edition."""
    if (not s.PERSONAL or at.time() < dt.time(8, 10) or at.date() != s.now().date()
            or not _weekly_lock.acquire(blocking=False)):
        return
    try:
        _send_weekly(at)
    except (ValueError, sqlite3.Error, TypeError, KeyError, OSError):
        # A damaged optional source or a disabled Windows profile can't stop papers.
        return
    finally:
        _weekly_lock.release()


def _send_weekly(at):
    day = at.date().isoformat()
    week = github_digest.week_of(at.date())

    def ready(c):
        if c.execute("SELECT 1 FROM users WHERE id=1 AND active").fetchone():
            return github_digest.weekly_items(c, at.date())
        return []

    with _history() as c:
        if not ready(c):
            return
    key, enabled, _ = prefs = _preferences()
    if not key or not enabled:
        return
    claimed = False

    def claim():
        nonlocal claimed
        with _history() as c:
            c.execute("BEGIN IMMEDIATE")
            _check_authorization(day, prefs)
            items = ready(c)
            if not items:
                raise ValueError("周报已处理或配置已改变。")
            title, body = github_digest.render_weekly(items, week)
            if len(body.encode()) > mobile_digest.MAX_BYTES or key.casefold() in (title + body).casefold():
                raise ValueError("无法安全发送周报。")
            c.execute("INSERT OR REPLACE INTO github_weekly_delivery(week,day,state) VALUES(?,?,'uncertain')",
                      (week, day))
            c.executemany("INSERT OR REPLACE INTO github_sent VALUES(?,?,'weekly',?)",
                          [(item["url"], item["repo"], day) for item in items])
        claimed = True
        return title, body

    state = _post(key, "", "", before_send=claim)
    with _history() as c:
        if claimed:
            c.execute("UPDATE github_weekly_delivery SET state=? WHERE week=?", (state, week))
        else:
            # Only a failed connection is safe to retry. Never replay a POST.
            c.execute("BEGIN IMMEDIATE")
            if not ready(c) or prefs != _preferences() or s.now().date() != at.date():
                return
            row = c.execute("SELECT failures FROM github_weekly_delivery WHERE week=?", (week,)).fetchone()
            failures = row[0] if row else 0
            retry = ""
            if state == "offline" and failures < 3:
                retry = (s.now() + dt.timedelta(minutes=(15, 30, 60)[failures])).isoformat(timespec="seconds")
            c.execute("INSERT OR REPLACE INTO github_weekly_delivery VALUES(?,?,?,?,?)",
                      (week, day, "pending" if retry else "rejected", retry, failures + 1))


def resume_pending(at):
    if not s.PERSONAL or _review_lock.locked():
        return
    day = at.date().isoformat()
    with s.db() as c:
        pending = c.execute("""SELECT 1 FROM mobile_outbox WHERE date=? AND due!='' AND due<=?
                               AND NOT EXISTS(SELECT 1 FROM mobile_push_history WHERE date=? AND daily=1)""",
                            (day, s.stamp(), day)).fetchone()
        if not pending:
            return
    auto_daily(day)
