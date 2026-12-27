"""Per-member Wechat-Scholar feeds. Only known channel identifiers reach the network."""

import json
import re
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from labbrief import store as s
from labbrief.feeds import ai4mat, sources, wechrss

CATALOG = sources.WX.removesuffix("channels/") + "channels.json"
ID = re.compile(r"(?:gh_[0-9a-f]{12}|wxid_[0-9]{13})\.xml")
BUILTIN = {k for k, v in sources.SOURCES.items() if v[3] == "wechat"}
_lock = threading.Lock()
RULES = [
    (
        "推广",
        r"【(?:广告|推广|商业合作)】|^(?:广告|推广|商讯)[|:丨]|优惠券|限时(?:特惠|优惠|折扣|抢购)|扫码下单|推荐顶配|立即抢购|折起抢购|团购价|扫码购买|限时免费领取",
    ),
    (
        "课程与直播",
        r"即将开讲|周末开讲|培训班|训练营招募|课程报名|直播预告|干货直播|扫码报名|限时招生|早鸟价|开课通知",
    ),
    (
        "招聘与招生",
        r"招聘(?:科研|博士|研究|\(|[一-鿿]{1,25}(?:助理|教授|研究员|博士))|(?:课题组|团队|高校|实验室|中心)招聘|招收.{0,35}(?:硕士|博士|研究生|全奖)|(?:研究生|博士|硕士)招生|诚聘|招聘启事",
    ),
    (
        "会议推广",
        r"征稿通知|开始报名|(?:会议|论坛|研讨会|大会|交流会).{0,25}(?:报名|轮通知|招商|征稿|\d{1,2}[月.]\d{1,2})|^(?:第.轮)?通知:.{0,45}(?:大会|研讨会|交流会)|活动预告",
    ),
]


def is_feed(source):
    return source in BUILTIN or source.startswith("wx:")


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


def catalog(update=False):
    path = s.DATA / "wx-catalog.json"
    if update:
        with _lock:
            try:
                data = sources.fetch(CATALOG)
                result = parse_catalog(data)
                tmp = path.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.replace(path)
                return {**result, ai4mat.KEY: ai4mat.NAME}
            except Exception as e:
                raise ValueError("更新目录失败，已保留原目录，请稍后重试") from e
    try:
        return {**parse_catalog(path.read_bytes()), ai4mat.KEY: ai4mat.NAME}
    except (OSError, ValueError, TypeError):
        return {ai4mat.KEY: ai4mat.NAME}


def subscriptions(c, uid):
    return [
        dict(r)
        for r in c.execute(
            "SELECT feed,name,topic,success,count,error FROM wx_subs WHERE uid=? AND active ORDER BY name",
            (uid,),
        )
    ]


def fetch_feed(feed, uid=None):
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
    rows = sources.rss(sources.fetch(sources.WX + feed), "", "paper", "wechat")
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
    except wechrss.Unavailable as exc:
        rows = []
        error = str(exc)
    except Exception:
        rows = []
        error = "未能取得文章，已保留历史记录，请稍后重试"
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        targets = c.execute(
            """SELECT w.uid,w.topic,w.name FROM wx_subs w JOIN users u ON w.uid=u.id
            JOIN switches t ON w.topic=t.code WHERE w.active AND u.active AND t.enabled AND w.feed=?
            AND (? IS NULL OR w.uid=?)""",
            (feed, uid, uid),
        ).fetchall()
        for owner, topic, name in targets:
            for row in rows:
                s.put(c, dict(row, source=name, topic=topic), owner, "wx:" + feed)
            if error:
                c.execute("UPDATE wx_subs SET error=? WHERE uid=? AND feed=?", (error, owner, feed))
            else:
                c.execute(
                    "UPDATE wx_subs SET success=?,count=?,error=NULL WHERE uid=? AND feed=?",
                    (s.stamp(), len(rows), owner, feed),
                )
    return {"count": len(rows), "error": error}


def refresh_all():
    with s.db() as c:
        keys = [
            r[0]
            for r in c.execute("""SELECT DISTINCT feed FROM wx_subs w JOIN users u ON w.uid=u.id
            JOIN switches t ON t.code=w.topic WHERE u.active AND w.active AND t.enabled""")
        ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in [pool.submit(sync, key) for key in keys]:
            future.result()


def pending(c, uid):
    return [dict(x) for x in c.execute("SELECT link,topic FROM wechrss_pending WHERE uid=?", (uid,))]


def change(uid, feed, action, topic):
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        existing = c.execute("SELECT active FROM wx_subs WHERE feed=? AND uid=?", (feed, uid)).fetchone()
        if action == "follow":
            name = catalog().get(feed)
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
    return sync(feed, uid)
