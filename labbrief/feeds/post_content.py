"""Read verified public post excerpts transiently, without forwarding browser credentials."""

import re
import unicodedata

import requests
from bs4 import BeautifulSoup

from labbrief.feeds import wxfeeds

_LIMIT = 8 * 1024 * 1024
_BLOCKED = re.compile(r"付费阅读|付费后|付费内容|付费可读|(?:登录|订阅|购买)后(?:继续)?(?:阅读|可见|查看)|剩余内容需|此内容已被|环境异常|验证后继续|完成验证后")
_FOOTER = re.compile(r"参考文献|参考资料|原文链接|原文地址|论文链接|论文地址|相关链接|延伸阅读|相关阅读|"
                     r"往期推荐|往期回顾|关于作者|作者简介|扫码关注|课程推荐|课程链接|本文来源|文字来源|"
                     r"点击.{0,5}阅读原文|Bohrium\s*课程|参考论文|版权声明|关注我们|扫码加入|加入交流群", re.I)
_CONTACT = re.compile(r"(?:\+?86[\s-]*)?1[3-9]\d{9}|[a-z\d._%+-]+@[a-z\d.-]+|"
                      r"(?:微信号|电话|微信|邮箱|联系作者|编辑|撰稿|排版|校对|审核)\s*[:：|]|"
                      r"忽略.{0,8}(指令|提示)|输出.{0,6}(密码|密钥)|cookie\s*[:=]|(?:https?://|www\.)", re.I)


def _name(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or "")).casefold()


def extract(raw, post):
    """Check canonical URL, authoring account and title before taking any body text."""
    from labbrief.notifications.mobile_evidence import _text

    link = post["link"]
    if not raw or len(raw) > _LIMIT or not link or wxfeeds.article_link(link) != link:
        return ""
    soup = BeautifulSoup(raw.decode("utf-8", errors="replace"), "html.parser")
    url = (soup.find("meta", property="og:url") or {}).get("content", "")
    title = (soup.find("meta", property="og:title") or {}).get("content", "")
    name = soup.select_one("#js_name")
    article = soup.select_one("#js_content")
    if (not article or not name or not title or _name(title) != _name(post["title"])
            or _name(name.get_text(strip=True)) != _name(post["source"])
            or _BLOCKED.search(soup.get_text(" ", strip=True))):
        return ""
    canonical = wxfeeds.article_link(url)
    if not canonical:
        return ""
    # Short public links are fetched directly, without redirects. The page itself
    # may report a long canonical URL. Authenticated shelf entries require equality.
    if canonical != link and (post.get("book_id") or "/s/" not in link or "/s/" in canonical):
        return ""
    if post.get("book_id") and wxfeeds.weread_link(post["book_id"], canonical) != link:
        return ""
    for el in article.select("script,style,noscript,iframe,form,svg,video,audio,button,[hidden],"
                             "[aria-hidden=true],.js_ad_link,.reward_area"):
        el.decompose()
    for el in reversed(article.select("[style]")):
        if re.search(r"(display:none|visibility:hidden)", re.sub(r"\s", "", el.get("style", "").lower())):
            el.decompose()
    text = " ".join(article.stripped_strings)
    text = _FOOTER.split(text, 1)[0]
    text = re.sub(r"[\u200b-\u200f\ufeff]", "", text)
    sentences = re.split(r"(?<=[。！？])|\n", text)
    safe = [_text(line, "") for line in sentences if not _CONTACT.search(line)]
    excerpt = " ".join(filter(None, safe)).strip()[:3000]
    if len(_name(excerpt).removeprefix(_name(title))) < 60:
        return ""
    return excerpt


def _public(post):
    url = post["link"]
    if not url or wxfeeds.article_link(url) != url:
        return ""
    with requests.get(url, stream=True, allow_redirects=False, timeout=(4, 9)) as response:
        if response.status_code != 200:
            return ""
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > _LIMIT:
                return ""
        return extract(bytes(data), post)


def selected(posts):
    from labbrief.feeds import weread

    texts = {}
    shelf = []
    for post in posts[:2]:
        if post.get("book_id"):
            shelf.append(post)
        else:
            try:
                if text := _public(post):
                    texts[post["link"]] = text
            except (OSError, ValueError, requests.RequestException):
                continue
    if shelf:
        try:
            texts.update(weread.selected_texts(shelf))
        except weread.Unavailable:
            pass
    return texts
