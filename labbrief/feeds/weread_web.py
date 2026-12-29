"""Read the user's WeRead bookshelf and the first page of a selected channel in an isolated browser."""

import datetime as dt
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from labbrief.feeds import sources

ORIGIN = "https://weread.qq.com"
BOOK = re.compile(r"MP_WXS_[1-9][0-9]{0,19}")
_ZONE = dt.timezone(dt.timedelta(hours=8))


class Unavailable(RuntimeError):
    """Safe to display. Never include browser errors, private responses, URLs or cookies."""


class Expired(Unavailable):
    def __init__(self):
        super().__init__("微信读书需要重新验证，请在设置 → 公众号中扫码。")


def browser_path():
    for path in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
        for root in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if os.environ.get(root) and (exe := Path(os.environ[root]) / path).is_file():
                return str(exe)
    return None


@contextmanager
def window(*, cookies=None):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=browser_path(), headless=cookies is not None, timeout=15000,
            args=["--window-size=1000,840"] if cookies is None else [],
        )
        try:
            ctx = browser.new_context(
                no_viewport=True, locale="zh-CN", timezone_id="Asia/Shanghai", accept_downloads=False,
                storage_state={"cookies": cookies, "origins": []} if cookies else None,
            )
            ctx.set_default_timeout(12000)
            yield ctx
        finally:
            browser.close()


def session(ctx):
    # Only this isolated context, never a personal Chrome profile or the QR login provider.
    cookies = [x for x in ctx.cookies(ORIGIN) if x["domain"].lstrip(".") == "weread.qq.com"]
    if not cookies:
        raise Expired()
    return cookies


def sign_in(ctx, cancel):
    page = ctx.new_page()
    page.goto(ORIGIN, wait_until="domcontentloaded")
    login = page.locator("a.wr_index_page_top_section_header_action_link").filter(has_text="登录").first
    login.wait_for(state="visible")
    if not page.url.startswith(ORIGIN + "/"):
        raise Unavailable("请检查微信读书官网连接。")
    login.click()
    page.bring_to_front()
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        if cancel.is_set() or page.is_closed():
            raise Unavailable("已取消微信读书登录。")
        if page.url.startswith(ORIGIN + "/") and (page.url.startswith(ORIGIN + "/web/") or not login.count()):
            page.wait_for_timeout(900)
            if page.url.startswith(ORIGIN + "/") and not login.count():
                return session(ctx)
        page.wait_for_timeout(500)
    raise Unavailable("等待扫码超时，请重新登录。")


def _check(payload):
    if not isinstance(payload, dict):
        raise Unavailable("微信读书页面未返回可用数据。")
    code = payload.get("errCode", payload.get("errcode", 0))
    if str(code) in ("-2010", "-2012", "-2041"):
        raise Expired()
    if code not in (None, 0, "0"):
        raise Unavailable("微信读书暂时无法同步，请稍后再试。")


def _check_http(status):
    if status in (401, 403):
        raise Expired()
    if status != 200:
        raise Unavailable("微信读书暂时无法访问，请稍后再试。")


def _channel(url, payload):
    location = urlsplit(url)
    if (location.scheme, location.netloc, location.path) != ("https", "weread.qq.com", "/web/mp/cover"):
        return None
    ids = parse_qs(location.query).get("bookId", [])
    if len(ids) != 1 or not BOOK.fullmatch(ids[0]):
        return None
    _check(payload)
    name = payload.get("name")
    if isinstance(name, str) and 0 < len(name.strip()) <= 100:
        return ids[0], name.strip()


def shelf(ctx):
    # The shelf is rendered by the site. Observe only the public account cards
    # it requests, never a list of personal books, reading activity or notes.
    covers = []
    page = ctx.new_page()

    def observe(response):
        if response.url.startswith(ORIGIN + "/web/mp/cover?"):
            covers.append(response)

    page.on("response", observe)
    page.goto(ORIGIN + "/web/shelf", wait_until="domcontentloaded")
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        page.wait_for_timeout(300)
        if page.url.rstrip("/") == ORIGIN or page.get_by_text("登录", exact=True).count():
            raise Expired()
        cards = page.locator('a.shelfBook[href^="/web/mp/reader/"]').count()
        if cards and len(covers) >= cards:
            break
    if urlsplit(page.url)[:3] != ("https", "weread.qq.com", "/web/shelf"):
        raise Expired()
    result = {}
    for response in covers:
        _check_http(response.status)
        channel = _channel(response.url, response.json())
        if channel:
            result[channel[0]] = channel[1]
    if not result and (cards or not page.locator(".shelf_list").count()):
        raise Unavailable("暂未读到书架中的公众号，请检查登录及网络。")
    return page, result


# Read the canonical URL from the public page header. Never guess a short
# WeChat URL from an internal WeRead ID, or store full text or signed links.
_HEADER = r"""async id => {
  const url = '/web/mp/content?reviewId=' + encodeURIComponent(id);
  const r = await fetch(url, {mode: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(9500)});
  if (!r.ok) return {status: r.status};
  const stream = r.body.getReader(), decoder = new TextDecoder();
  let text = '';
  try {
    while (text.length < 131072) {
      const {value,done} = await stream.read();
      if (done) break;
      text += decoder.decode(value,{stream:true});
      if (text.includes('og:url')) {
        const tag = document.createElement('template');
        tag.innerHTML = text;
        const link = tag.content.querySelector('meta[property="og:url"]')?.content;
        if (link) return {status:r.status,link};
      }
      if (text.includes('</head>')) break;
    }
  } finally { await stream.cancel(); }
  let code = 0;
  try { const body=JSON.parse(text); code=body.errCode || body.errcode || 0; } catch {}
  return {status:r.status,errCode:code};
}"""


def _metadata(group, sub, book_id, name):
    review = sub.get("review") or {}
    info = review.get("mpInfo") or {}
    rid = review.get("reviewId") or sub.get("reviewId")
    if not isinstance(rid, str) or not re.fullmatch(book_id + r"_[a-zA-Z0-9_~-]{1,180}", rid):
        return None
    if info.get("mp_name") != name or (review.get("belongBookId") or review.get("bookId")) != book_id:
        return None
    title = sources.plain(info.get("title") or "")
    stamp = info.get("time") or review.get("createTime") or group.get("createTime")
    if not title or not re.fullmatch("[1-9][0-9]{9}", str(stamp)):
        return None
    published = dt.datetime.fromtimestamp(int(stamp), _ZONE)
    return rid, dict(title=title[:300], date=published.date().isoformat(),
                     published=published.isoformat(), excerpt="")


def parse_articles(data, book_id, name, cache, lookup):
    from labbrief import store as s
    from labbrief.feeds import wxfeeds

    _check(data)
    today = s.now().date()
    entries = {}
    for group in data.get("reviews") or []:
        for sub in group.get("subReviews") or []:
            item = _metadata(group, sub, book_id, name)
            if item and item[1]["date"] <= today.isoformat():
                entries[item[0]] = item[1]
    if not entries:
        raise Unavailable("微信读书未返回该号的有效文章，已保留历史记录。")
    rows, links = [], {}
    newest = sorted(entries.items(), key=lambda p: p[1]["published"], reverse=True)[:20]
    for index, (rid, row) in enumerate(newest):
        key = s.sha(rid)
        link = wxfeeds.weread_link(book_id, cache.get(key))
        # Older posts cannot enter a morning brief. Keep the latest item for quiet channels.
        if not link and (index == 0 or wxfeeds.recent_post(row["date"], today)):
            link = wxfeeds.weread_link(book_id, lookup(rid))
        if link and link.startswith("https://mp.weixin.qq.com/s?"):
            links[key] = link
            rows.append(dict(row, url=link))
    if not rows:
        raise Unavailable("未识别到可核对的微信原文链接，已保留历史文章。")
    return sources.latest_wechat(rows, limit=20), links


def _listing(ctx, books, book_id, name):
    if not BOOK.fullmatch(book_id) or not name or books.get(book_id) != name:
        raise Unavailable("当前微信读书书架未找到该公众号，请核对账号与名称。")
    # Use this isolated session without opening the article in the reader or marking it read.
    response = ctx.request.get(ORIGIN + "/web/mp/articles", params={"bookId": book_id, "offset": 0},
                               timeout=12000, max_redirects=0)
    try:
        _check_http(response.status)
        data = response.json()
        _check(data)
        return data
    finally:
        response.dispose()


def read_selected(ctx, posts, cache):
    """Only fetch free posts already matched to this account's public article URLs."""
    from labbrief import store as s
    from labbrief.feeds import post_content

    _, books = shelf(ctx)
    texts, pages, attempted = {}, {}, set()
    for post in posts[:2]:
        book, name, link = post["book_id"], post["source"], post["link"]
        if books.get(book) != name or link not in cache.get(book, {}).values():
            continue
        if book not in pages:
            pages[book] = _listing(ctx, books, book, name)
        for group in pages[book].get("reviews") or []:
            for sub in group.get("subReviews") or []:
                row = _metadata(group, sub, book, name)
                if not row or cache[book].get(s.sha(row[0])) != link:
                    continue
                rid, meta = row
                if (sub["review"]["mpInfo"].get("payType") not in (0, "0")
                        or meta["title"] != post["title"] or meta["date"] != post["date"]):
                    continue
                if link in attempted:
                    continue
                if attempted:
                    time.sleep(2)
                attempted.add(link)
                response = ctx.request.get(ORIGIN + "/web/mp/content", params={"reviewId": rid},
                                           timeout=15000, max_redirects=0)
                try:
                    _check_http(response.status)
                    if text := post_content.extract(response.body(), post):
                        texts[link] = text
                except Expired:
                    raise
                except Unavailable:
                    if texts:
                        return texts
                    raise
                finally:
                    response.dispose()
    return texts


def read_channel(ctx, book_id, name, cache):
    page, books = shelf(ctx)
    data = _listing(ctx, books, book_id, name)
    last = 0.0

    def lookup(rid):
        nonlocal last
        wait = last + 2 - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        last = time.monotonic()
        result = page.evaluate(_HEADER, rid)
        _check_http(result["status"])
        _check(result)
        return result.get("link")

    return parse_articles(data, book_id, name, cache, lookup)
