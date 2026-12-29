"""Subscriptions selected from the personal WeRead bookshelf."""

import datetime as dt
import re

from labbrief import store as s
from labbrief.feeds import public_wechat, sources, weread_web, wxfeeds


FEED = re.compile(r"wr-([1-9][0-9]{0,19})")
EVIDENCE = "微信读书题录"


def _read(book_id, name):
    from labbrief.feeds import weread

    rows = []
    # Project only public fields. Reader IDs, session data and reading activity
    # must never enter the library, backups or mobile digest.
    today = s.now().date()
    for item in weread.articles(book_id, name):
        link = wxfeeds.weread_link(book_id, item.get("url"))
        title = sources.plain(item.get("title"))
        if not title or not link:
            continue
        try:
            day = dt.date.fromisoformat(item.get("date"))
        except (TypeError, ValueError):
            continue
        if day > today:
            continue
        excerpt = sources.plain(item.get("excerpt"))[:3000]
        rows.append(dict(type="clue", topic="paper", source=name, title=title[:700], url=link,
                         date=day.isoformat(), published=sources.publication_time(item.get("published") or ""),
                         excerpt=excerpt, evidence=EVIDENCE))
    if not rows:
        raise weread_web.Unavailable("微信读书暂无可核对的公众号文章，请稍后再试")
    return sources.latest_wechat(rows, limit=20)


def subscribe(book_id: str):
    from labbrief.feeds import weread

    if not s.PERSONAL or not isinstance(book_id, str) or not weread_web.BOOK.fullmatch(book_id):
        raise ValueError("请从微信读书书架选择公众号")
    feed = "wr-" + book_id.removeprefix("MP_WXS_")
    try:
        name = next((account["name"] for account in weread.accounts() if account["id"] == book_id), "")
        if not name:
            raise ValueError("未在微信读书书架中找到该公众号，请重新读取书架")
        with s.db() as c:
            public_wechat.check_subscription(c, feed, name)
            if any(name == row["name"] for row in wxfeeds.builtins(s.modules(c)).values()):
                raise ValueError("该公众号已内置，请在信息源中管理")
        rows = _read(book_id, name)
    except weread_web.Unavailable as exc:
        raise ValueError(str(exc)) from None
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        public_wechat.check_subscription(c, feed, name)
        c.execute("""INSERT INTO wx_subs(uid,feed,name,topic) VALUES(1,?,?,'paper')
                     ON CONFLICT(uid,feed) DO UPDATE SET name=excluded.name,topic='paper',active=1""",
                  (feed, name))
        return dict(feed=feed, name=name, **wxfeeds.save_rows(c, feed, 1, rows))


def fetch(feed):
    match = FEED.fullmatch(feed)
    if not s.PERSONAL or not match:
        raise ValueError("无效的微信读书订阅标识")
    with s.db() as c:
        saved = c.execute("""SELECT name FROM wx_subs WHERE uid=1 AND active
                             AND topic='paper' AND feed=?""", (feed,)).fetchone()
    if not saved:
        raise ValueError("未订阅此公众号")
    return _read("MP_WXS_" + match[1], saved[0])
