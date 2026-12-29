"""Per-member Wechat-Scholar feeds. Only known channel identifiers reach the network."""

import base64
import datetime as dt
import json
import re
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from labbrief import store as s
from labbrief.feeds import ai4mat, sources, wechrss, weread_web

ID = re.compile(r"(?:gh_[0-9a-f]{12}|wxid_[0-9]{13})\.xml")
POST_DAYS = 7
BUILTIN = {k for k, v in sources.SOURCES.items() if v[3] == "wechat"}
_lock = threading.Lock()
RULES = [
    (
        "推广",
        r"【(?:广告|推广|商业合作)】|^(?:广告|推广|商讯)[|:丨]|优惠券|限时(?:特惠|优惠|折扣|抢购)|扫码下单|推荐顶配|立即抢购|折起抢购|团购价|扫码购买|限时免费领取",
    ),
    (
        "课程与直播",
        r"即将开讲|周末开讲|培训(?:班|通知|报名)|训练营招募|课程(?:报名|预告)|直播预告|【直播】|干货直播|扫码报名|限时招生|早鸟价|开课通知",
    ),
    (
        "招聘与招生",
        r"招聘(?:科研|博士|研究|\(|[一-鿿]{1,25}(?:助理|教授|研究员|博士))|(?:课题组|团队|高校|实验室|中心)招聘|招收.{0,35}(?:硕士|博士|研究生|全奖)|(?:研究生|博士|硕士)招生|诚聘|招聘启事|招生简章|【招聘】",
    ),
    (
        "会议推广",
        r"征稿通知|开始报名|(?:会议|论坛|研讨会|大会|交流会).{0,25}(?:报名|通知|招商|征稿|\d{1,2}[月.]\d{1,2})|^(?:第.轮)?通知:.{0,45}(?:大会|研讨会|交流会)|活动预告",
    ),
]


def is_feed(source):
    return source in BUILTIN or source.startswith("wx:")


def article_link(raw):
    """Return a public article URL only, dropping share and tracking parameters."""
    if not isinstance(raw, str) or len(raw) > 4096:
        return ""
    try:
        link = wechrss.normalize(raw)
    except ValueError:
        return ""
    if re.fullmatch(r"https://mp\.weixin\.qq\.com/s/[\w-]{22}", link, re.ASCII):
        return link
    if not link.startswith("https://mp.weixin.qq.com/s?"):
        return ""
    patterns = {"__biz": r"[a-zA-Z0-9_+-]{5,48}={0,2}", "mid": r"[1-9][0-9]{0,15}",
                "idx": r"[1-9][0-9]{0,2}", "sn": r"[A-Fa-f0-9]{32}"}
    params = parse_qs(urlsplit(raw).query, keep_blank_values=True)
    for name, pattern in patterns.items():
        values = params.get(name, [])
        if len(values) != 1 or not re.fullmatch(pattern, values[0]):
            return ""
    return link


def weread_link(book_id, raw):
    """WeChat long links encode the decimal WeRead account number in __biz."""
    if not isinstance(book_id, str) or not weread_web.BOOK.fullmatch(book_id):
        return ""
    link = article_link(raw)
    if not link.startswith("https://mp.weixin.qq.com/s?"):
        return link
    number = book_id.removeprefix("MP_WXS_")
    expected = base64.b64encode(number.encode("ascii")).decode("ascii")
    biz = parse_qs(urlsplit(link).query)["__biz"][0]
    return link if biz in (expected, expected.rstrip("=")) else ""


def recent_post(date, day):
    try:
        return 0 <= (day - dt.date.fromisoformat(date)).days < POST_DAYS
    except (TypeError, ValueError):
        return False


def fresh_posts(c, code, rows):
    """Keep old document IDs and reading marks when a feed used tracking URLs."""
    today = s.now().date()
    old = {}
    for (raw,) in c.execute(
        "SELECT payload FROM evidence WHERE owner=0 AND source=? AND json_extract(payload,'$.date')>=?",
        (code, (today - dt.timedelta(days=POST_DAYS - 1)).isoformat()),
    ):
        url = json.loads(raw).get("url")
        if link := article_link(url):
            old[link] = url
    return [dict(row, url=old.get(row["url"], row["url"])) for row in rows
            if recent_post(row["date"], today)]


def ad_reason(title):
    line = re.sub(r"[\s\u200b-\u200f\ufeff]+", "", unicodedata.normalize("NFKC", title))
    return next((reason for reason, pattern in RULES if re.search(pattern, line)), "")


def parse_catalog(data):
    entries = {}
    for row in json.loads(data):
        if not isinstance(row, dict):
            continue
        key, name = row.get("Id"), row.get("Title")
        if isinstance(key, str) and ID.fullmatch(key) and isinstance(name, str) and name.strip():
            entries[key] = name.strip()[:100]
    if not entries:
        raise ValueError("公众号目录为空")
    return entries


def _snapshot():
    # Public account metadata only. Each ID was consistent across the feed's
    # public article links at the time of the Wechat-Scholar directory snapshot.
    return json.loads(Path(__file__).with_name("wechat_accounts.json").read_text("utf-8"))


def account_ids():
    return {feed: biz for feed, (_, biz) in _snapshot().items()}


def builtins(active):
    if active.get("topic_search"):
        return {}
    return {
        url.removeprefix(sources.WX): {"name": name, "active": bool(active.get(code) and active.get(topic))}
        for code, (name, topic, url, kind) in s.SOURCES.items() if kind == "wechat"
    }


def catalog(update=False):
    path = s.DATA / "wx-catalog.json"
    if update:
        with _lock:
            try:
                data = sources.wechat_data("channels.json")
                result = parse_catalog(data)
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(path)
            except Exception as e:
                raise ValueError("更新目录失败，已保留原目录，请稍后重试") from e
    else:
        try:
            result = parse_catalog(path.read_bytes())
        except (OSError, ValueError, TypeError):
            result = {feed: name for feed, (name, _) in _snapshot().items()} if s.PERSONAL else {}
    if s.PERSONAL:
        # A partial directory refresh must not hide channels now offered by choice.
        for code in BUILTIN:
            name, _, url, _ = s.SOURCES[code]
            result.setdefault(url.removeprefix(sources.WX), name)
    return {**result, ai4mat.KEY: ai4mat.NAME}


def subscriptions(c, uid):
    return [
        dict(r)
        for r in c.execute(
            "SELECT feed,name,topic,success,count,error FROM wx_subs WHERE uid=? AND active ORDER BY name",
            (uid,),
        )
    ]


def fetch_feed(feed, uid=None):
    if s.PERSONAL and uid in (None, 1) and feed.startswith("wr-"):
        from labbrief.feeds import weread_feed

        return weread_feed.fetch(feed)
    if s.PERSONAL and feed.endswith("-index") and feed != ai4mat.KEY:
        from labbrief.feeds import research_wechat

        return research_wechat.fetch(feed)
    if s.PERSONAL and feed.startswith("rss-"):
        from labbrief.feeds import public_wechat

        return public_wechat.fetch(feed)
    if feed.startswith("wechrss-"):
        if uid is None:
            raise wechrss.Unavailable("需要指定成员账号才可同步 WechRss 公众号")
        return wechrss.fetch(feed, uid)
    if feed.startswith("wewe-"):
        raise wechrss.Unavailable("WeWe RSS 已停用，请取消此旧订阅并通过 WechRss 重新添加")
    if feed == ai4mat.KEY:
        return ai4mat.read()
    if not ID.fullmatch(feed):
        raise ValueError("无效的公众号标识")
    rows = sources.rss(sources.wechat_data("channels/" + feed), "", "paper", "wechat")
    if s.PERSONAL:
        items = [dict(r, url=link) for r in rows if (link := article_link(r["url"]))]
    else:
        items = [r for r in rows if urlsplit(r["url"]).hostname == "mp.weixin.qq.com"]
    if not items:
        raise ValueError("来源暂无可用文章")
    return sources.latest_wechat(items)


def _sync_wechrss(feed, uid=None):
    with s.db() as c:
        targets = c.execute(
            """SELECT w.uid,w.topic,w.name FROM wx_subs w JOIN users u ON w.uid=u.id
            JOIN switches t ON w.topic=t.code WHERE w.active AND u.active AND t.enabled AND w.feed=?
            AND (? IS NULL OR w.uid=?)""",
            (feed, uid, uid),
        ).fetchall()
    last = {"count": 0, "error": None}
    for owner, topic, name in targets:
        error = None
        try:
            rows = fetch_feed(feed, owner)
        except wechrss.Unavailable as exc:
            rows = []
            error = str(exc)
        except Exception:
            rows = []
            error = "未能取得文章，已保留历史记录，请稍后重试"
        with s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            still = c.execute(
                """SELECT w.topic,w.name FROM wx_subs w JOIN users u ON w.uid=u.id
                JOIN switches t ON w.topic=t.code WHERE w.active AND u.active AND t.enabled
                AND w.feed=? AND w.uid=?""",
                (feed, owner),
            ).fetchone()
            if still:
                cur_topic, cur_name = still
                for row in rows:
                    s.put(c, dict(row, source=cur_name, topic=cur_topic), owner, "wx:" + feed)
                if error:
                    c.execute("UPDATE wx_subs SET error=? WHERE uid=? AND feed=?", (error, owner, feed))
                else:
                    c.execute(
                        "UPDATE wx_subs SET success=?,count=?,error=NULL WHERE uid=? AND feed=?",
                        (s.stamp(), len(rows), owner, feed),
                    )
        last = {"count": len(rows), "error": error}
    return last


def sync(feed, uid=None):
    if feed.startswith("wechrss-"):
        return _sync_wechrss(feed, uid)
    # Fetch once for all subscribers during scheduled refresh. Re-check subscriptions
    # after downloading, so unfollowing during a request cannot reactivate a feed.
    error = None
    try:
        rows = fetch_feed(feed, uid)
    except (wechrss.Unavailable, weread_web.Unavailable) as exc:
        rows = []
        error = str(exc)
    except Exception:
        rows = []
        error = "未能取得文章，已保留历史记录，请稍后重试"
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        return save_rows(c, feed, uid, rows, error)


def save_rows(c, feed, uid, rows, error=None):
    result = {"count": len(rows), "error": error}
    if rows and feed.startswith("chip-"):
        result["latestDate"] = max(r["date"] for r in rows)
    targets = c.execute(
        """SELECT w.uid,w.topic,w.name FROM wx_subs w JOIN users u ON w.uid=u.id
        JOIN switches t ON w.topic=t.code WHERE w.active AND u.active AND t.enabled AND w.feed=?
        AND (? IS NULL OR w.uid=?)""",
        (feed, uid, uid),
    ).fetchall()
    for owner, topic, name in targets:
        docs = {s.put(c, dict(row, source=name, topic=topic), owner, "wx:" + feed) for row in rows}
        if s.PERSONAL and uid == 1 and topic == "paper":
            from labbrief.recommendations import editor

            pref, active = s.rules(c, uid), s.modules(c)
            result["matched"] = sum(
                editor.match(item, pref, active)[0]
                for doc, item in s.visible(c, uid).items() if doc in docs
            )
        if error:
            c.execute("UPDATE wx_subs SET error=? WHERE uid=? AND feed=?", (error, owner, feed))
        else:
            c.execute(
                "UPDATE wx_subs SET success=?,count=?,error=NULL WHERE uid=? AND feed=?",
                (s.stamp(), len(rows), owner, feed),
            )
    return result


def refresh_all(*, since=None):
    with s.db() as c:
        keys = [
            r[0]
            for r in c.execute("""SELECT DISTINCT feed FROM wx_subs w JOIN users u ON w.uid=u.id
            JOIN switches t ON t.code=w.topic WHERE u.active AND w.active AND t.enabled
            AND (? IS NULL OR coalesce(w.success,'')<?)""", (since, since))
        ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in [pool.submit(sync, key) for key in keys]:
            future.result()


def pending(c, uid):
    return [dict(x) for x in c.execute("SELECT link,topic FROM wechrss_pending WHERE uid=?", (uid,))]


def change(uid, feed, action, topic):
    rows = None
    name = None
    if s.PERSONAL and action == "follow":
        from labbrief.feeds import public_wechat, research_wechat, wx_directory

        if uid != 1 or topic != "paper":
            raise ValueError("请选择个人论文订阅")
        if feed.startswith("rss-"):
            names, _, urls = wx_directory.directory()
            if feed not in urls:
                raise ValueError("目录中没有此订阅源，请更新目录")
            return public_wechat.subscribe(urls[feed], expected=names[feed])
        name = research_wechat.INDEX_NAMES.get(feed) or catalog().get(feed)
        with s.db() as c:
            if feed in builtins(s.modules(c)):
                raise ValueError("该公众号已内置，请在信息源中管理")
            if not name or not s.enabled(c, topic):
                raise ValueError("请从目录选择公众号和已开启的板块")
            public_wechat.check_subscription(c, feed, name)
        # Validate the first batch before saving a new personal subscription.
        try:
            rows = fetch_feed(feed, uid)
        except Exception:
            raise ValueError("暂时无法取得该公众号的文章，未订阅。请稍后重试") from None
        if not rows:
            raise ValueError("此来源暂无可用文章，未订阅")
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        existing = c.execute("SELECT active FROM wx_subs WHERE feed=? AND uid=?", (feed, uid)).fetchone()
        if action == "follow":
            if s.PERSONAL:
                public_wechat.check_subscription(c, feed, name)
            name = name or catalog().get(feed)
            if not name or topic not in s.TOPICS or not s.enabled(c, topic):
                raise ValueError("请从目录选择公众号和已开启的板块")
            c.execute(
                """INSERT INTO wx_subs(uid,feed,name,topic) VALUES(?,?,?,?)
              ON CONFLICT(uid,feed) DO UPDATE SET name=excluded.name,topic=excluded.topic,active=1""",
                (uid, feed, name, topic),
            )
        elif not existing or not existing[0]:
            raise ValueError("未订阅此公众号")
        elif action == "remove":
            c.execute("UPDATE wx_subs SET active=0 WHERE uid=? AND feed=?", (uid, feed))
            return {"ok": True}
        elif action != "sync":
            raise ValueError("未知操作")
        if rows is not None:
            return save_rows(c, feed, uid, rows)
    return sync(feed, uid)
