"""Optional personal GitHub briefing. Network reads are anonymous and outside delivery."""

import datetime as dt
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

from labbrief import store as s
from labbrief.notifications import mobile_digest


MAX_REPOS = 8
WEEKLY_LIMIT = 10
_TRENDING = "https://github.com/trending?since=weekly"
_REPO = re.compile(
    r"(?:https://github\.com/)?([a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?)/([a-z0-9_.-]{1,104})/?",
    re.ASCII | re.I,
)
_SECRET = re.compile(r"gh[pousr]_|github_pat_|SCT[0-9]|sk-[a-z0-9_-]{8,}|bearer\s|api[_-]?key|password", re.I)
_lock = threading.Lock()
_guide_lock = threading.Lock()


def init(c):
    if not s.PERSONAL:
        return
    c.execute("""CREATE TABLE IF NOT EXISTS github_settings(
              id INTEGER PRIMARY KEY CHECK(id=1), config TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS github_cache(
              source TEXT PRIMARY KEY, attempted TEXT NOT NULL, synced TEXT NOT NULL,
              items TEXT NOT NULL, error TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS github_sent(
              url TEXT PRIMARY KEY, repo TEXT NOT NULL, kind TEXT NOT NULL, day TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS github_guides(
              week TEXT PRIMARY KEY, items TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS github_weekly_delivery(
              week TEXT PRIMARY KEY, day TEXT NOT NULL, state TEXT NOT NULL,
              retry_at TEXT NOT NULL DEFAULT '', failures INTEGER NOT NULL DEFAULT 0)""")


def _repo(value):
    match = _REPO.fullmatch(value.strip()) if isinstance(value, str) and len(value) <= 180 else None
    if match and "--" not in match[1] and not _SECRET.search(value):
        name = re.sub(r"\.git$", "", match[2], flags=re.I)
        if 1 <= len(name) <= 100 and name not in (".", ".."):
            return match[1] + "/" + name
    raise ValueError("请输入公开仓库的 owner/repo 或 https://github.com/owner/repo，不含参数或凭据。")


def settings(c):
    if s.PERSONAL:
        row = c.execute("SELECT config FROM github_settings WHERE id=1").fetchone()
        if row:
            return {"introductions": False, **json.loads(row[0])}
    return dict(weekly=False, repos=[], mobile=False, mode="daily", nextWeekly="", introductions=False)


def _sources(config):
    return (["weekly"] if config["weekly"] else []) + config["repos"]


def _next_monday(today):
    return (today + dt.timedelta(days=(-today.weekday()) % 7)).isoformat()


def week_of(today):
    return (today - dt.timedelta(days=today.weekday())).isoformat()


def configure(c, *, weekly, repos, mobile, mode="daily", introductions=False):
    if not s.PERSONAL:
        raise ValueError("仅限个人版")
    if mode not in ("daily", "weekly", "releases") or not isinstance(repos, list):
        raise ValueError("请核对 GitHub 订阅方式")
    if type(weekly) is not bool or type(mobile) is not bool or type(introductions) is not bool:
        raise ValueError("请核对 GitHub 订阅开关")
    unique = {}
    for raw in repos:
        name = _repo(raw)
        unique.setdefault(name.lower(), name)
        if len(unique) > MAX_REPOS:
            raise ValueError(f"最多关注 {MAX_REPOS} 个公开仓库")
    config = dict(weekly=weekly, repos=list(unique.values()), mobile=mobile and bool(weekly or unique),
                  mode=mode, nextWeekly="", introductions=weekly and introductions)
    old = settings(c)
    if config["mobile"] and (weekly or mode == "weekly"):
        # Opting in on a Tuesday must not replay Monday's missed digest.
        keep = old["weekly"] == weekly and old["mobile"]
        config["nextWeekly"] = (keep and old["nextWeekly"]) or _next_monday(s.now().date())
    c.execute("INSERT OR REPLACE INTO github_settings VALUES(1, ?)", (s.pack(config),))
    removed = set(_sources(old)) - set(_sources(config))
    if (old["mode"] == "releases") != (mode == "releases"):
        removed.update(old["repos"])
    c.executemany("DELETE FROM github_cache WHERE source=?", [(key,) for key in removed])
    return config


def _get(url, *, missing=False):
    # Explicit no-op auth prevents requests from silently using the user's .netrc.
    headers = {"User-Agent": "LabBrief-GitHub", "Accept-Language": "en-US"}
    with requests.get(url, headers=headers, auth=lambda req: req, timeout=(4, 7),
                      stream=True, allow_redirects=False) as response:
        if missing and response.status_code == 404:
            return None
        if response.status_code != 200:
            raise ValueError("GitHub HTTP " + str(response.status_code))
        data = bytearray()
        deadline = time.monotonic() + 12
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > 2 * 1024 * 1024 or time.monotonic() > deadline:
                raise ValueError("GitHub 响应过大或超时")
    return bytes(data) if url == _TRENDING else json.loads(data)


def _text(raw, limit=120):
    if not isinstance(raw, str) or not raw.strip():
        return ""
    line = " ".join(raw.strip().splitlines()[0].split())
    if not line.isprintable() or _SECRET.search(line) or re.search(r"[:][/][/]|@|[<>]|www\.", line, re.I):
        return ""
    return line if len(line) <= limit else line[:limit - 1] + "…"


def _trending(today):
    page = BeautifulSoup(_get(_TRENDING), "html.parser")
    items = []
    seen = set()
    for article in page.select("article.Box-row"):
        link = article.select_one("h2 a[href]")
        label = article.select_one("span.float-sm-right")
        stars = label and re.fullmatch(r"([0-9][0-9,]*) stars? this week", label.get_text(" ", strip=True))
        if not link or not stars or not link["href"].startswith("/"):
            continue
        try:
            repo = _repo(link["href"][1:])
        except ValueError:
            continue
        if repo.lower() in seen:
            continue
        seen.add(repo.lower())
        summary = article.find("p")
        language = article.select_one('[itemprop="programmingLanguage"]')
        items.append(dict(kind="weekly", repo=repo, title=f"本周新增 {stars[1]} 星",
                          detail=_text(summary.get_text(" ", strip=True), 360) if summary else "",
                          language=_text(language.get_text(strip=True), 32) if language else "",
                          date=today.isoformat(), url="https://github.com/" + repo))
        if len(items) == WEEKLY_LIMIT:
            break
    if not items:
        raise ValueError("未取得本周榜单")
    return items


def _date(value):
    stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("无效日期")
    return stamp.astimezone(s.CN)


def _updates(repo, today, mode):
    repo = _repo(repo)
    base = "https://api.github.com/repos/" + repo
    root = "https://github.com/" + repo
    start = today - dt.timedelta(days=6)
    items = []
    release = _get(base + "/releases/latest", missing=True)
    published = None
    if release is not None:
        tag = release["tag_name"]
        if (release["draft"] is not False or release["prerelease"] is not False
                or not isinstance(tag, str) or not _text(tag) or len(tag) > 100
                or not re.fullmatch(r"[\w.+/-]+", tag) or ".." in tag or tag.startswith("/")):
            raise ValueError("无效的公开版本")
        published = _date(release["published_at"])
        if start <= published.date() <= today:
            name = _text(release.get("name"))
            items.append(dict(kind="release", repo=repo, title="正式版 " + tag,
                              detail=name if name != tag else "", date=published.date().isoformat(),
                              url=root + "/releases/tag/" + quote(tag, safe="/")))
    if mode == "releases":
        if release is None and _get(base)["private"] is not False:
            raise ValueError("未找到公开仓库")
        return items
    # Omitting the sha query parameter selects the repository's default branch.
    try:
        data = _get(base + "/commits?per_page=1")
    except (requests.RequestException, ValueError):
        if items:  # A public release is useful even if the commits endpoint is unavailable.
            return items
        raise
    if not isinstance(data, list):
        raise ValueError("无效的提交列表")
    if data:
        commit = data[0]["commit"]
        sha = data[0]["sha"]
        when = _date(commit["committer"]["date"])
        if (start <= when.date() <= today and (not published or when > published)
                and re.fullmatch(r"[a-f0-9]{40}", sha)):
            items.append(dict(kind="commit", repo=repo, title="默认分支更新 " + sha[:7],
                              detail=_text(commit["message"]), date=when.date().isoformat(),
                              url=root + "/commit/" + sha))
    return items


def refresh(*, force=False, generate=True):
    _collect(force)
    if s.PERSONAL and generate:
        introduce_week()


def _collect(force):
    """Refresh only due sources. Never hold a database lock across network I/O."""
    if not s.PERSONAL or not _lock.acquire(blocking=False):
        return
    try:
        now = s.now()
        with s.db() as c:
            config = settings(c)
            due = []
            for source in _sources(config):
                row = c.execute("SELECT attempted,error,synced,items FROM github_cache WHERE source=?", (source,)).fetchone()
                if source == "weekly" and config["introductions"]:
                    saved = c.execute("SELECT items FROM github_guides WHERE week=?", (week_of(now.date()),)).fetchone()
                    if saved:
                        if not row or row[1] or row[2][:10] < week_of(now.date()) or row[3] != saved[0]:
                            c.execute("INSERT OR REPLACE INTO github_cache VALUES('weekly',?,?,?,'')",
                                      (s.stamp(), s.stamp(), saved[0]))
                        continue
                delay = 30 if force or (row and row[1]) else 60
                new_week = source == "weekly" and row and row[0][:10] < week_of(now.date())
                if not row or new_week or now - _date(row[0]) >= dt.timedelta(minutes=delay):
                    due.append(source)
        if not due:
            return

        def fetch(source):
            try:
                if source == "weekly":
                    return _trending(now.date())
                return _updates(source, now.date(), config["mode"])
            except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError, OverflowError):
                return None

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(fetch, due))
        with s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if settings(c) != config:
                return
            stamp = s.stamp()
            for source, items in zip(due, results):
                if items is None:
                    msg = "周榜暂不可用" if source == "weekly" else source + " 无法同步，请核对公开仓库或稍后重试"
                    c.execute("""INSERT INTO github_cache VALUES(?,?,'','[]',?)
                              ON CONFLICT(source) DO UPDATE SET attempted=excluded.attempted, error=excluded.error""",
                              (source, stamp, msg))
                else:
                    c.execute("INSERT OR REPLACE INTO github_cache VALUES(?,?,?,?,'')",
                              (source, stamp, stamp, s.pack(items)))
            c.execute("DELETE FROM github_sent WHERE day<?", ((now.date() - dt.timedelta(days=14)).isoformat(),))
    finally:
        _lock.release()


def _valid_item(item, source):
    """Only render a public GitHub link matching the configured source and type."""
    try:
        repo = _repo(item["repo"])
        if (repo != item["repo"] or item["title"] != _text(item["title"])
                or item["detail"] != _text(item["detail"], 360 if source == "weekly" else 120) or not item["title"]
                or not isinstance(item["date"], str)):
            return False
        root = "https://github.com/" + repo
        if source == "weekly":
            if dt.date.fromisoformat(item["date"]).isoformat() != item["date"]:
                return False
            return (item["kind"] == "weekly" and item["url"] == root
                    and all(item.get(k, "") == _text(item.get(k, ""), limit)
                            for k, limit in (("intro", 200), ("audience", 100), ("language", 32))))
        if repo != source:
            return False
        if item["kind"] == "commit":
            return bool(re.fullmatch(re.escape(root) + "/commit/[a-f0-9]{40}", item["url"]))
        tag = item["title"].removeprefix("正式版 ")
        return (item["kind"] == "release" and re.fullmatch(r"[\w.+/-]+", tag)
                and not tag.startswith("/") and ".." not in tag
                and item["url"] == root + "/releases/tag/" + quote(tag, safe="/"))
    except (ValueError, TypeError, AttributeError, KeyError):
        return False


def _weekly_cache(c, today, *, current=True):
    row = c.execute("SELECT synced,items,error FROM github_cache WHERE source='weekly'").fetchone()
    if not row or not row[0] or (current and row[2]):
        return []
    since = week_of(today) if current else (today - dt.timedelta(days=6)).isoformat()
    if not since <= _date(row[0]).date().isoformat() <= today.isoformat():
        return []
    items = json.loads(row[1])
    if not isinstance(items, list) or not 1 <= len(items) <= WEEKLY_LIMIT:
        return []
    if any(not _valid_item(item, "weekly") or not since <= item["date"] <= today.isoformat() for item in items):
        return []
    return items if len({item["repo"].lower() for item in items}) == len(items) else []


def needs_guide(c):
    config = settings(c)
    today = s.now().date()
    return (config["weekly"] and config["introductions"] and bool(_weekly_cache(c, today))
            and not c.execute("SELECT 1 FROM github_guides WHERE week=?", (week_of(today),)).fetchone())


def introduce_week():
    if not s.PERSONAL or not _guide_lock.acquire(blocking=False):
        return
    try:
        from labbrief.feeds import github_guide

        today = s.now().date()
        week = week_of(today)
        with s.db() as c:
            if not needs_guide(c):
                return
            items = _weekly_cache(c, today)
        # Bind the charge to one immutable public list. A restart or a repeated
        # refresh cannot authorize a second batch in the same calendar week.
        original = s.pack(items)

        def authorize():
            with s.db() as c:
                c.execute("BEGIN IMMEDIATE")
                if (week_of(s.now().date()) != week or not needs_guide(c)
                        or s.pack(_weekly_cache(c, today)) != original):
                    return False
                c.execute("INSERT INTO github_guides VALUES(?,?)", (week, original))
                c.execute("DELETE FROM github_guides WHERE week<?", (week,))
                return True

        github_guide.enrich(items, _get, authorize)
        with s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if week_of(s.now().date()) != week or not settings(c)["introductions"]:
                return
            if not c.execute("UPDATE github_guides SET items=? WHERE week=? AND items=?",
                             (s.pack(items), week, original)).rowcount:
                return
            c.execute("UPDATE github_cache SET items=? WHERE source='weekly' AND items=?",
                      (s.pack(items), original))
    finally:
        _guide_lock.release()


def _updates_for_day(c, config, today, *, mobile):
    day = today.isoformat()
    monday = week_of(today)
    start = (today - dt.timedelta(days=6)).isoformat()
    sent = {row[0]: row[1:] for row in c.execute(
        "SELECT url,repo,kind,day FROM github_sent WHERE day<=? AND kind!='weekly'", (day,)
    )}
    seen = {url: row for url, row in sent.items() if mobile or row[2] != day}
    daily_sent = {repo.lower() for repo, kind, date in seen.values() if date == day}
    weekly_sent = {repo.lower() for repo, kind, date in seen.values() if date >= monday}
    scheduled = not mobile or day >= config["nextWeekly"]
    for source in config["repos"]:
        row = c.execute("SELECT synced,items,error FROM github_cache WHERE source=?", (source,)).fetchone()
        if not row or not row[0] or (mobile and row[2]):
            continue
        if mobile and not 0 <= (today - _date(row[0]).date()).days <= 1:
            continue
        if source.lower() in daily_sent:
            continue
        if config["mode"] == "weekly" and (not scheduled or source.lower() in weekly_sent):
            continue
        for item in json.loads(row[1]):
            if not _valid_item(item, source) or not start <= item["date"] <= day:
                continue
            if mobile and config["mode"] == "weekly" and item["date"] > monday:
                continue
            if item["url"] not in seen and (item["kind"] == "release" or config["mode"] != "releases"):
                yield item
                break


def weekly_items(c, today):
    """Return only this week's public list, excluding old and current claims."""
    config = settings(c)
    if (not config["weekly"] or not config["mobile"] or today.isoformat() < config["nextWeekly"]
            or (config["introductions"] and _guide_lock.locked())):
        return []
    week = week_of(today)
    if c.execute("SELECT 1 FROM github_sent WHERE kind='weekly' AND day>=?", (week,)).fetchone():
        return []
    delivery = c.execute("SELECT state,retry_at FROM github_weekly_delivery WHERE week=?", (week,)).fetchone()
    if delivery and (delivery[0] != "pending" or delivery[1] > s.stamp()):
        return []
    return _weekly_cache(c, today)


def snapshot(c, day=None):
    config = settings(c)
    today = dt.date.fromisoformat(day) if day else s.now().date()
    if not _sources(config):
        return dict(**config, items=[], lastSync="", error="", weekOf="", weeklyStatus=None, generating=False)
    status = c.execute("SELECT synced,error FROM github_cache").fetchall()
    monday = week_of(today)
    if config["nextWeekly"] and config["nextWeekly"] <= today.isoformat():
        delivered = c.execute("""SELECT 1 FROM github_sent WHERE day>=? AND day<=?
                              AND ((? AND kind='weekly') OR (NOT ? AND kind!='weekly')) LIMIT 1""",
                              (monday, today.isoformat(), config["weekly"], config["weekly"])).fetchone()
        if config["weekly"] and not delivered:
            delivered = c.execute("SELECT 1 FROM github_weekly_delivery WHERE week=? AND state!='pending'",
                                  (monday,)).fetchone()
        config["nextWeekly"] = _next_monday(today + dt.timedelta(days=1)) if delivered else monday
    weekly = _weekly_cache(c, today, current=False) if config["weekly"] else []
    items = list(_updates_for_day(c, config, today, mobile=False)) + weekly
    latest = c.execute("SELECT day,state FROM github_weekly_delivery ORDER BY week DESC LIMIT 1").fetchone()
    delivery = None
    if latest:
        message = {"pending": "尚未发出，稍后重试", "accepted": "Server酱已受理，请在微信确认",
                   "uncertain": "发送结果未知，请在微信核实，本周不会自动重发",
                   "rejected": "发送失败，请检查微信配置或额度"}[latest[1]]
        delivery = dict(date=latest[0], state=latest[1], message=message)
    return dict(**config, items=items, lastSync=max((row[0] for row in status), default=""),
                error="；".join(row[1] for row in status if row[1]),
                weekOf=week_of(dt.date.fromisoformat(weekly[0]["date"])) if weekly else "",
                weeklyStatus=delivery, generating=config["introductions"] and _guide_lock.locked())


def has_mobile(c, day):
    config = settings(c)
    return config["mobile"] and any(_updates_for_day(c, config, dt.date.fromisoformat(day), mobile=True))


def append_mobile(c, day, body):
    """Only followed repositories belong in the daily paper message."""
    config = settings(c)
    count = 0
    if not config["mobile"]:
        return body, count
    for item in _updates_for_day(c, config, dt.date.fromisoformat(day), mobile=True):
        label = mobile_digest._escape(item["repo"])
        text = mobile_digest._escape(item["title"]) + " · " + item["date"]
        prefix = body + "\n\n" if body else ""
        if not count:
            prefix += "**GitHub 关注更新**\n\n"
        draft = prefix + f"[{label}]({item['url']}) · {text}"
        if len(draft.encode()) > mobile_digest.MAX_BYTES:
            continue
        full = draft + "  \n" + mobile_digest._escape(item["detail"])
        body = full if item["detail"] and len(full.encode()) <= mobile_digest.MAX_BYTES else draft
        count += 1
        c.execute("INSERT OR REPLACE INTO github_sent VALUES(?,?,?,?)",
                  (item["url"], item["repo"], item["kind"], day))
    return body, count


def render_weekly(items, week):
    """A standalone message retains every project introduction and link."""
    escape = mobile_digest._escape
    parts = [f"**GitHub Trending · 全站周榜**  \n{week} 当周 · {len(items)} 个项目 · 按榜单原顺序"]
    for rank, item in enumerate(items, 1):
        name = escape(item["repo"])
        info = " · ".join(escape(x) for x in (item.get("language"), item["title"]) if x)
        intro = item.get("intro") or item["detail"] or "项目未提供简介，可点仓库名查看原始说明。"
        entry = f"**{rank:02}**　[{name}]({item['url']})  \n{info}\n\n{escape(intro)}"
        if item.get("audience"):
            entry += "  \n**适用场景**　" + escape(item["audience"])
        parts.append(entry)
    if any(item.get("intro") for item in items):
        parts.append("中文导读由 AI 根据项目公开简介及可获取的 README 摘选整理，未实测项目。")
    return f"研讯 · GitHub 周报 {week[5:]} · {len(items)} 个项目", "\n\n---\n\n".join(parts)
