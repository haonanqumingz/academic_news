"""Additional public RSS directories. Download an individual feed only on subscription."""

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bs4 import BeautifulSoup
from defusedxml import ElementTree as XML
from defusedxml.common import DefusedXmlException

from labbrief import store as s
from labbrief.feeds import sources, wxfeeds

XLAB = "Wechat2RSS"
PEI = "DecemberPei"
BEST = "BestBlogs"
LISTS = {
    XLAB: ("https://wechat2rss.xlab.app/list/all", "https://wechat2rss.xlab.app/feed/"),
    PEI: ("https://decemberpei.cyou/wechatrss/", "https://decemberpei.cyou/rssbox/"),
    BEST: ("https://raw.githubusercontent.com/ginobefun/BestBlogs/main/opml/platforms/wechat.opml",
           "https://wechat2rss.bestblogs.dev/feed/"),
}
_lock = threading.Lock()
_recent = None


def _valid(provider, filename, name):
    pattern = r"[a-f0-9]{40}\.xml" if provider == BEST else r"[\w-]+\.xml"
    return (isinstance(filename, str) and re.fullmatch(pattern, filename, re.ASCII)
            and isinstance(name, str) and len(name) <= 100 and name.strip()
            and not re.search(r"[\x00-\x1f\x7f<>\ud800-\udfff]", name))


def _opml(body):
    try:
        root = XML.fromstring(body, forbid_dtd=True)
    except (XML.ParseError, DefusedXmlException, LookupError, ValueError) as exc:
        raise ValueError("无法读取 BestBlogs 公众号目录") from exc
    if root.tag != "opml":
        raise ValueError("BestBlogs 公众号目录格式不正确")
    for node in root.iterfind("./body//outline"):
        if node.get("type", "rss").lower() == "rss" and node.get("xmlUrl"):
            yield node.get("text") or node.get("title", ""), node.get("xmlUrl")


def _html(provider, body):
    soup = BeautifulSoup(body.decode("utf-8"), "html.parser")
    for node in soup.select("a[href]" if provider == XLAB else "li"):
        name = node.get_text(" ", strip=True)
        if provider == XLAB:
            yield name, node["href"]
        else:
            row = re.fullmatch(r"微信公众号-(.{1,100}?)\s*[:：]\s*(https://\S+)", name)
            if row:
                yield row.groups()


def read_list(provider):
    if not s.PERSONAL:
        raise ValueError("仅个人版提供扩展公众号目录")
    page, prefix = LISTS[provider]
    body = sources.fetch(page, timeout=(5, 12), allow_redirects=provider != BEST)
    result = {}
    entries = _opml(body) if provider == BEST else _html(provider, body)
    for name, url in entries:
        filename = url[len(prefix):]
        if url.startswith(prefix) and _valid(provider, filename, name):
            result.setdefault(filename, name.strip())
    if not result:
        raise ValueError("未读取到公众号目录")
    return result


def _cache():
    # An older cache can still carry a newer version of an existing directory.
    # Fill missing providers individually from the bundled snapshot.
    listings = {}
    for path in (s.DATA / "wx-extended.json", Path(__file__).with_name("wx_directory.json")):
        try:
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, dict):
                for provider in LISTS:
                    if provider not in listings and isinstance(data.get(provider), dict):
                        listings[provider] = data[provider]
                if len(listings) == len(LISTS):
                    break
        except (OSError, ValueError):
            pass
    return {provider: listings.get(provider, {}) for provider in LISTS}


def refresh(*, automatic=False):
    """Reuse recent results across finder windows. A manual refresh always retries."""
    global _recent
    if not s.PERSONAL:
        raise ValueError("仅个人版提供扩展公众号目录")
    failed = []
    path = s.DATA / "wx-extended.json"
    with _lock, ThreadPoolExecutor(max_workers=len(LISTS) + 1) as pool:
        if automatic and _recent:
            previous, deadline, errors = _recent
            if previous == path and time.monotonic() < deadline and path.is_file():
                return list(errors)
        data = _cache()
        jobs = {"Wechat-Scholar": pool.submit(wxfeeds.catalog, update=True)}
        jobs.update({provider: pool.submit(read_list, provider) for provider in LISTS})
        for provider, job in jobs.items():
            try:
                entries = job.result()
            except Exception:
                failed.append(provider)
                continue
            if provider in LISTS:
                data[provider] = entries
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        tmp.replace(path)
        # Retry an unavailable directory sooner, without polling for each name typed.
        _recent = path, time.monotonic() + (300 if failed else 3600), tuple(failed)
    return failed


def directory():
    from labbrief.feeds import research_wechat

    if not s.PERSONAL:
        raise ValueError("仅个人版提供扩展公众号目录")
    names = wxfeeds.catalog()
    urls, providers = {}, {}
    names.update(research_wechat.NAMES)
    providers.update({key: "公开索引 · 部分收录" for key in research_wechat.NAMES})
    known = {"".join(name.casefold().split()) for name in names.values()}
    listings = _cache()
    # For these two accounts BestBlogs supplies per-post dates missing on DecemberPei.
    # Resolve new directory choices here. Existing subscriptions use their saved URLs.
    dated = {"半导体行业观察", "半导体芯闻"}.intersection(
        "".join(name.split()) for file, name in listings.get(BEST, {}).items() if _valid(BEST, file, name)
    )
    for provider, (_, prefix) in LISTS.items():
        for file, name in listings.get(provider, {}).items():
            if not _valid(provider, file, name):
                continue
            normalized = "".join(name.casefold().split())
            if normalized in known or (provider == PEI and normalized in dated):
                continue
            url = prefix + file
            key = "rss-" + s.sha(url)[:32]
            names[key], providers[key], urls[key] = name.strip(), provider, url
            known.add(normalized)
    # Prefer a full channel when an account is also credited in a partial index.
    for key, name in research_wechat.INDEX_NAMES.items():
        normalized = "".join(name.casefold().split())
        if normalized not in known:
            names[key] = name
            providers[key] = "半导体所官网 · 目次" if key == research_wechat.JOS_KEY else "芯知精选 · 部分收录"
            known.add(normalized)
    return names, providers, urls
