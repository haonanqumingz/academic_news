"""WeChat original links from the public semiconductor digests at 芯知博客."""

import datetime as dt
import re
import threading
import time
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from defusedxml import ElementTree as XML

from labbrief import store as s
from labbrief.feeds import public_wechat, sources, wxfeeds

INDEX = "https://blog.iccourt.com/feed.php?cate=7"
# Public __biz values in the original links in issues 004–010. Require both the
# account ID and the byline. A mixed collection must never be saved as one feed.
_ACCOUNTS = {
    "Mzg4MTkxMjI5Mg==": "功率半导体生态圈",
    "MzAxMTk2NjU2Mg==": "行家说三代半",
    "Mzk0MjY3NzA1NQ==": "碳化硅MOS与SiC模块技术漫谈",
    "MzYyMjQ3OTI3Mw==": "SiC产学研",
    "MzkzNDcyMzI2MA==": "碳化硅技术",
    "MzYzOTM3MjIyNw==": "碳化硅内参",
    "MzkzNzg4MjYwMQ==": "晏小北",
    "Mzk2NDU3NTA3NA==": "Jeff的芯片世界",
    "MzkwNjMzODUxOQ==": "学晶圆",
    "MzE5MTcxMzc3NQ==": "苏州实验室的半导体之窗",
    "Mzk3NTIzNDczNg==": "芯域前沿",
    "Mzk0NDUxNDI0Nw==": "十二芯座",
    "MzkzNTkyOTc3NQ==": "半导体封装",
    "MzkwNDY4NDUzNw==": "锐芯闻",
    "MzY5MzIzNTczNQ==": "微纳米工坊",
    "MzA5NTYzOTk3MQ==": "半导体工程师潇威",
    "MzYyMTMyMjE5Ng==": "资深半导体人",
    "MzU2OTA1NDA2OQ==": "SEMI炉管设备攻城狮",
    "MzAxMTgwMzU4NA==": "半导体在线",
    "MzkxNTY0NTI4OA==": "光学与半导体综研",
    "Mzk2NDM3ODg0MQ==": "半导体技术前沿",
    "Mzg5NDg5NTQ0Mg==": "半导体行业前沿",
    "MzkwMTYxMzY2MA==": "芯联汇",
    "MzY5NTM1NDM0MA==": "芯思考力",
    "MzIwNzYzMjIyNg==": "今日半导体",
    "MzUxNjE2NTYwNA==": "天天IC",
    "Mzk0ODg0MzM1OA==": "芯项目1FIM",
}
IDS = {f"chip-{biz.rstrip('=')}-index": biz for biz in _ACCOUNTS}
NAMES = {key: _ACCOUNTS[biz] for key, biz in IDS.items()}
_CREDIT = re.compile(r"(?:来源：)?(.{1,60}?)\s+[·|]\s+(?:(\d{4})-)?(\d{1,2})[-月](\d{1,2})日?")
_lock = threading.Lock()
_cached = {}
_expires = 0


def _post(anchor, issue, index_url):
    link = wxfeeds.article_link(anchor["href"])
    if not link:
        return
    biz = parse_qs(urlsplit(link).query).get("__biz", [""])[0]
    if biz not in _ACCOUNTS:
        return
    # List items in issue 010, paragraphs in 005–009, separate cards in 004.
    block = anchor.find_parent("li") or anchor.find_parent("p")
    if not block:
        return
    if block.get_text(strip=True) == anchor.get_text(strip=True) and block.name == "p":
        block = block.parent
    if len(block.find_all("a", href=True, limit=2)) != 1:
        return
    parts = list(block.stripped_strings)
    if len(parts) < 2 or not (credit := _CREDIT.fullmatch(parts[1])):
        return
    name, year, month, day = credit.groups()
    if name != _ACCOUNTS[biz]:
        return
    title = parts[0] if block.name == "li" else re.sub(r"^\d{1,2}\.?\s+", "", parts[0])
    if not title or len(title) > 350:
        return
    # The issue supplies the year only. Never use its publication day for a post.
    y = int(year) if year else issue.year - int(issue.month == 1 and month == "12")
    posted = dt.date(y, int(month), int(day))
    if posted > issue:
        return
    return dict(type="clue", topic="paper", source=name, title=title, url=link,
                date=posted.isoformat(), evidence="芯知博客 · 半导体精选索引", index_url=index_url)


def parse(body):
    root = XML.fromstring(body, forbid_dtd=True)
    by_name = {}
    for item in root.findall("./channel/item"):
        url = item.findtext("link") or ""
        if not re.match(r"半导体精选\d+\b", item.findtext("title") or "") or not re.fullmatch(
                r"https://blog\.iccourt\.com/\?id=\d+", url):
            continue
        try:
            issue = parsedate_to_datetime(item.findtext("pubDate") or "").date()
        except (ValueError, OverflowError):
            continue
        page = BeautifulSoup(item.findtext("description") or "", "html.parser")
        for anchor in page.select("a[href]"):
            try:
                row = _post(anchor, issue, url)
            except (ValueError, OverflowError):
                continue
            if row:
                by_name.setdefault(row["source"], []).append(row)
    if not by_name:
        raise ValueError("芯知精选里没有可核对的公众号文章")
    return by_name


def fetch(feed):
    global _cached, _expires
    if not s.PERSONAL or feed not in NAMES:
        raise ValueError("未知的芯片公众号索引")
    # One shared public feed for all accounts during a scheduled sync.
    with _lock:
        if time.monotonic() >= _expires:
            _cached = parse(public_wechat._download(INDEX))
            _expires = time.monotonic() + 900
        rows = _cached.get(NAMES[feed])
        if not rows:
            raise ValueError("这期精选中暂无该账号的可核对文章")
        return sources.latest_wechat(rows)
