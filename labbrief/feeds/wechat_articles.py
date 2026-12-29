"""Recognize a shared WeChat article and save a single post in the personal library."""

import re
from urllib.parse import parse_qs, urlsplit

import requests
from bs4 import BeautifulSoup, ParserRejectedMarkup

from labbrief import store as s
from labbrief.feeds import chip_wechat, sources, wx_directory, wxfeeds

_SHARE = re.compile(
    r"""(?<![A-Za-z0-9.+_-])(?ai:https?://mp\.weixin\.qq\.com/)[^\s<>"'“”‘’，。；！？、【】（）《》]+"""
)
_BIZ = re.compile(r"""\b(?:var\s+biz|window\.biz)\s*=\s*['"]([a-zA-Z0-9_+-]{5,48}={0,2})['"]""")
_LIMIT = 512 * 1024


def _link(text):
    if isinstance(text, str) and len(text) <= 4096 and text.count("://") == 1:
        match = _SHARE.search(text)
        if match:
            raw = match[0].rstrip(".,;!)]}").replace("&amp;", "&")
            if url := wxfeeds.article_link(raw):
                return url
    raise ValueError("请粘贴一条完整的微信文章链接（mp.weixin.qq.com）")


def _biz(url):
    return parse_qs(urlsplit(url).query).get("__biz", [""])[0]


def _preview(url):
    """Read public metadata only. Do not follow a redirect or execute page scripts."""
    empty = ("", "", "")
    try:
        response = requests.get(url, allow_redirects=False, timeout=(3, 5), stream=True)
        try:
            if response.status_code in (301, 302, 303, 307, 308):
                target = response.headers.get("Location", "")
                if not _SHARE.fullmatch(target):
                    return empty
                target = wxfeeds.article_link(target)
                return _biz(target), "", ""
            if response.status_code != 200:
                return empty
            data = bytearray()
            for chunk in response.iter_content(16384):
                data.extend(chunk[:_LIMIT - len(data)])
                if len(data) == _LIMIT:
                    break
        finally:
            response.close()
    except (requests.RequestException, OSError):
        return empty
    try:
        soup = BeautifulSoup(data.decode("utf-8", errors="replace"), "html.parser")
    except ParserRejectedMarkup:
        return empty
    biz = next((m[1] for script in soup.find_all("script") if (m := _BIZ.search(script.string or ""))), "")
    account = soup.find(id="js_name")
    title = soup.find("meta", property="og:title")
    return (biz, account.get_text(strip=True)[:100] if account else "",
            (title.get("content") or "").strip()[:700] if title else "")


def _articles(c):
    for item in s.visible(c, 1).values():
        if "mp.weixin.qq.com" in item["url"] and (url := wxfeeds.article_link(item["url"])):
            yield url, item


def _existing(articles, link):
    # Older copies can have distinct IDs for different share parameters.
    return max((item for url, item in articles if url == link),
               key=lambda item: ("save" in item["activity"], not item["private"], item["id"]),
               default=None)


def _feed(item):
    code = item.get("wxFeed", "")
    if code in wxfeeds.BUILTIN:
        return s.SOURCES[code][2].removeprefix(sources.WX)
    return code


def resolve(link):
    url = _link(link)
    with s.db() as c:
        articles = list(_articles(c))
        builtins = wxfeeds.builtins(s.modules(c))
        followed = {row["feed"]: row["name"] for row in wxfeeds.subscriptions(c, 1)}
        ids = {**wxfeeds.account_ids(), **chip_wechat.IDS}
        ids.update((feed, biz) for feed, biz in c.execute("SELECT feed,biz FROM personal_wx_rss")
                   if feed in followed and biz)
    names = {**wx_directory.directory()[0], **followed, **{key: entry["name"] for key, entry in builtins.items()}}
    item = _existing(articles, url)
    original = _biz(url)
    biz, name, title = original, "", item["title"] if item else ""
    if not item and not biz:
        biz, name, title = _preview(url)
    feed = _feed(item) if item else ""
    if feed not in names:
        candidates = {key for key in names if biz and ids.get(key) == biz}
        if not candidates:
            for raw, row in articles:
                key = _feed(row)
                if key in names and (raw == url or (biz and key not in ids and _biz(raw) == biz)):
                    candidates.add(key)
        # Extended RSS directories often know only the display name. If the
        # public account ID is unknown locally, preview the canonical link once.
        if (original and not item and not candidates and original not in ids.values()
                and not sources._PRIVATE_TERM.search(original)):
            page_biz, name, title = _preview(url)
            if page_biz and page_biz != original:
                name = title = ""
        if name and not candidates:
            candidates = {key for key in names if names[key] == name and (not biz or key not in ids)}
        feed = next(iter(candidates)) if len(candidates) == 1 else ""
    return dict(url=url, title=title, name=names.get(feed, name), feed=feed,
                saved=bool(item and "save" in item["activity"]), doc=item["id"] if item else None)


def bookmark(link, title=""):
    url = _link(link)
    if not isinstance(title, str):
        raise ValueError("文章标题无效")
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if not all(s.enabled(c, code) for code in ("favorites", "manual", "paper")):
            raise ValueError("请先开启收藏、手动添加和专业论文")
        item = _existing(_articles(c), url)
        if item:
            doc = item["id"]
        else:
            post = dict(type="clue", topic="paper", title=title.strip() or "微信文章 · " + url[-8:],
                        source="微信单篇收藏", url=url)
            doc = s.put(c, post, owner=1, code="wx:bookmark")
        s.activity(c, 1, doc, "save")
        return {"id": doc}
