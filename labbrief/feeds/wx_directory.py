"""Additional public RSS directories. Download an individual feed only on subscription."""

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bs4 import BeautifulSoup

from labbrief import store as s
from labbrief.feeds import sources, wxfeeds

XLAB = "Wechat2RSS"
PEI = "DecemberPei"
LISTS = {
    XLAB: ("https://wechat2rss.xlab.app/list/all", "https://wechat2rss.xlab.app/feed/"),
    PEI: ("https://decemberpei.cyou/wechatrss/", "https://decemberpei.cyou/rssbox/"),
}
_lock = threading.Lock()


def read_list(provider):
    page, prefix = LISTS[provider]
    soup = BeautifulSoup(sources.fetch(page, timeout=(5, 12)).decode("utf-8"), "html.parser")
    result = {}
    for node in soup.select("a[href]" if provider == XLAB else "li"):
        name = node.get_text(" ", strip=True)
        if provider == XLAB:
            url = node["href"]
        else:
            row = re.fullmatch(r"微信公众号-(.{1,100}?)\s*[:：]\s*(https://\S+)", name)
            if not row:
                continue
            name, url = row.groups()
        if url.startswith(prefix) and re.fullmatch(r"[\w-]+\.xml", url[len(prefix):], re.ASCII):
            if name and len(name) <= 100:
                result[url[len(prefix):]] = name
    if not result:
        raise ValueError("未读取到公众号目录")
    return result


def _cache():
    for path in (s.DATA / "wx-extended.json", Path(__file__).with_name("wx_directory.json")):
        try:
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, dict) and all(isinstance(data.get(p), dict) for p in LISTS):
                return data
        except (OSError, ValueError):
            pass
    return {provider: {} for provider in LISTS}


def refresh():
    """Retain the last usable version of each unreachable directory."""
    failed = []
    with _lock, ThreadPoolExecutor(max_workers=3) as pool:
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
        path = s.DATA / "wx-extended.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        tmp.replace(path)
    return failed


def directory():
    from labbrief.feeds import research_wechat

    names = wxfeeds.catalog()
    urls, providers = {}, {}
    names.update(research_wechat.NAMES)
    providers.update({key: "公开索引 · 部分收录" for key in research_wechat.NAMES})
    known = {name.casefold() for name in names.values()}
    listings = _cache()
    for provider, (_, prefix) in LISTS.items():
        for file, name in listings[provider].items():
            if not re.fullmatch(r"[\w-]+\.xml", file, re.ASCII) or not isinstance(name, str):
                continue
            if not name or name.casefold() in known:
                continue
            url = prefix + file
            key = "rss-" + s.sha(url)[:32]
            names[key], providers[key], urls[key] = name, provider, url
            known.add(name.casefold())
    return names, providers, urls
