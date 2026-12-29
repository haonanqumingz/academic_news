"""Public research pages linking to credited WeChat posts and journal issue lists."""

import datetime as dt
import re

from bs4 import BeautifulSoup, ParserRejectedMarkup

from labbrief.feeds import chip_wechat, sources, wxfeeds

NAMES = {"scholar-friends-index": "学术之友", "computational-materials-index": "计算材料学"}
JOS_KEY = "jos-index"
JOS_NAME = "半导体学报（目次）"
JOS = "https://lab.semi.ac.cn/info/index.htm"
INDEX_NAMES = {**NAMES, JOS_KEY: JOS_NAME, **chip_wechat.NAMES}
ABACUS = "https://mcresearch.github.io/abacus-user-guide/news.html"
XJTU = "https://gr.xjtu.edu.cn/pli/zh_CN/zdylm/1068311/list/index.htm"
_COVERAGE = re.compile(r"[（(]([^()（）:：]{1,250})[:：]([^()（）:：]{1,300})[）)]")


def _abacus(page, name):
    for row in page.find_all("tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) != 4 or cells[3].get_text(strip=True) != name:
            continue
        title = cells[0].get_text().strip()
        links = cells[1].find_all("a", href=True)
        if not title or len(links) != 1 or not (url := wxfeeds.article_link(links[0]["href"])):
            continue
        try:
            date = dt.date.fromisoformat(cells[2].get_text(strip=True).replace("/", "-"))
        except ValueError:
            continue
        yield dict(type="clue", topic="paper", source=name, title=title, url=url,
                   date=date.isoformat(), evidence="ABACUS 新闻稿索引", index_url=ABACUS)


def _xjtu(page, name):
    # One numbered publication per paragraph. Its coverage note names several
    # outlets and a shared topic, but supplies neither post titles nor post dates.
    for paragraph in page.find_all("p"):
        links = [a for a in paragraph.find_all("a", href=True) if a.get_text(strip=True) == name]
        if len(links) != 1 or not (url := wxfeeds.article_link(links[0]["href"])):
            continue
        # Bind the topic to this anchor, not an unlinked mention elsewhere.
        links[0].replace_with("\ufffc")
        text = " ".join(paragraph.get_text().split())
        if text.count("\ufffc") != 1 or not re.fullmatch(r"\[\d+\][^\[\]]+", text):
            continue
        topics = [topic.strip() for outlets, topic in _COVERAGE.findall(text)
                  if "\ufffc" in re.split(r"\s*[,，、]\s*", outlets.strip()) and topic.strip()]
        if len(topics) == 1:
            yield dict(type="clue", topic="paper", source=name, title="关联主题 · " + topics[0],
                       url=url, date="", evidence="西安交大教师主页索引", index_url=XJTU)


def _jos(page, name):
    # The publisher identifies the issue but supplies no WeChat publication date.
    for row in page.select('h2[title="JOS最新目次"] + div.con-group-item > ul.item-ul > li'):
        links = row.find_all("a", href=True)
        if len(links) != 1 or not (url := wxfeeds.article_link(links[0]["href"])):
            continue
        title = links[0].get_text(strip=True)
        if re.fullmatch(r"半导体学报(?:\(英文\)|（英文）)20\d{2}年第[1-9]\d?期目次", title):
            yield dict(type="clue", topic="paper", source=name, title=title, url=url,
                       date="", evidence="半导体所官网期刊目录", index_url=JOS)


def fetch(feed):
    if feed in chip_wechat.NAMES:
        return chip_wechat.fetch(feed)
    if feed == JOS_KEY:
        name, indexes = JOS_NAME, ((JOS, _jos),)
    elif feed in NAMES:
        name, indexes = NAMES[feed], ((ABACUS, _abacus), (XJTU, _xjtu))
    else:
        raise ValueError("未知的公众号索引")
    items = []
    for url, parse in indexes:
        try:
            page = BeautifulSoup(sources.fetch(url).decode("utf-8"), "html.parser")
        except (OSError, ValueError, ParserRejectedMarkup):
            continue
        items.extend(parse(page, name))
    if not items:
        raise ValueError("公开索引暂无可核对的微信原文")
    return sources.latest_wechat(items)
