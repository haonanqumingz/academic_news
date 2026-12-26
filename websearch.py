"""Per-user web search enhancement (Route A: Tavily + Bocha, usable together).

Supplements free arXiv + OpenAlex + WechRss sources with live bilingual web
search for university press releases, lab blogs, GitHub releases, and newly
published articles. Both Tavily and Bocha can be configured and enabled at the
same time: when both are active, English queries route to Tavily and Chinese
queries route to Bocha (merging and deduplicating by URL).
Credentials are stored per user in runtime/search/ outside team.sqlite3.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

import store as s
from labris import dois, url
from sources import CN, dateval, plain

DEFAULT_QUERIES = [
    "machine learning force field OR interatomic potential OR MLIP new paper",
    "equivariant interatomic potential OR foundation MLIP arXiv",
    "机器学习力场 原子间势 材料计算 新进展",
    "分子动力学 第一性原理 机器学习势 顶刊",
]

PROVIDERS: dict[str, dict[str, Any]] = {
    "tavily": {
        "name": "Tavily",
        "label": "Tavily（每月 1000 次免费，英文科研强）",
        "endpoint": "https://api.tavily.com/search",
        "regUrl": "https://app.tavily.com/home",
        "hint": "适合抓英文期刊官网、arXiv、GitHub 与海外高校新闻。",
    },
    "bocha": {
        "name": "博查 Bocha",
        "label": "博查 Bocha（按量计费，中文高校新闻强）",
        "endpoint": "https://api.bochaai.com/v1/web-search",
        "regUrl": "https://open.bochaai.com/",
        "hint": "适合抓国内高校官网新闻稿、中文学术社区与解读。",
    },
}

_SEARCH_CACHE: dict[tuple[int, str], float] = {}
_HAS_CJK = re.compile(r"[\u4e00-\u9fff]")


def _dir() -> Path:
    return s.DATA / "search"


def _path(uid: int) -> Path:
    return _dir() / f"user-{int(uid)}.json"


def _mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return key[:4] + "…" + key[-4:]


def _normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    queries = raw.get("queries")
    if not isinstance(queries, list) or not queries:
        queries = list(DEFAULT_QUERIES)
    days = max(1, min(14, int(raw.get("days") or 3)))
    enabled = bool(raw.get("enabled", True))
    engines: dict[str, dict[str, Any]] = {}
    # Backward-compatible migration from single-provider schema
    legacy_prov = str(raw.get("provider") or "").strip().lower()
    legacy_key = str(raw.get("apiKey") or "").strip()
    for code in PROVIDERS:
        sub = raw.get("engines", {}).get(code) if isinstance(raw.get("engines"), dict) else None
        if isinstance(sub, dict):
            key = str(sub.get("apiKey") or "").strip()
            on = bool(sub.get("enabled", bool(key)))
        elif legacy_prov == code and legacy_key:
            key = legacy_key
            on = enabled
        else:
            key = ""
            on = False
        engines[code] = {"enabled": on and bool(key), "apiKey": key}
    return {
        "enabled": enabled,
        "days": days,
        "queries": [str(q).strip()[:160] for q in queries if str(q).strip()][:6] or list(DEFAULT_QUERIES),
        "engines": engines,
        "updatedAt": int(raw.get("updatedAt") or 0),
    }


def load_config(uid: int) -> dict[str, Any] | None:
    if not uid:
        return None
    p = _path(uid)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        return _normalize_config(data)
    except Exception:
        return None


def active_providers(cfg: dict[str, Any] | None) -> list[str]:
    if not cfg or not cfg.get("enabled", True):
        return []
    engines = cfg.get("engines") or {}
    return [code for code in PROVIDERS if (engines.get(code) or {}).get("enabled") and (engines.get(code) or {}).get("apiKey")]


def configured(uid: int) -> bool:
    return bool(active_providers(load_config(uid)))


def public_config(uid: int) -> dict[str, Any]:
    cfg = load_config(uid) or _normalize_config({})
    act = active_providers(cfg)
    eng_pub = {}
    for code in PROVIDERS:
        sub = cfg["engines"][code]
        eng_pub[code] = {
            "enabled": bool(sub["enabled"]),
            "configured": bool(sub["apiKey"]),
            "keyHint": _mask_key(sub["apiKey"]),
        }
    return {
        "configured": bool(act),
        "enabled": bool(cfg["enabled"]),
        "active": act,
        "engines": eng_pub,
        "queries": cfg["queries"],
        "days": cfg["days"],
        "updatedAt": cfg["updatedAt"],
        "providers": PROVIDERS,
        "defaultQueries": list(DEFAULT_QUERIES),
    }


def save_config(
    uid: int,
    *,
    provider: str = "",
    api_key: str = "",
    engines: dict[str, dict[str, Any]] | None = None,
    queries: list[str] | None = None,
    days: int = 3,
    enabled: bool = True,
) -> dict[str, Any]:
    if not uid:
        raise ValueError("仅支持为个人账号配置联网搜索")
    existing = load_config(uid) or _normalize_config({})
    merged_engines: dict[str, dict[str, Any]] = {}

    if isinstance(engines, dict):
        for code in PROVIDERS:
            prev = existing["engines"][code]
            inc = engines.get(code) if isinstance(engines.get(code), dict) else {}
            if inc.get("clear"):
                key = ""
                on = False
            else:
                new_key = str(inc.get("apiKey") or "").strip()
                key = new_key if new_key else prev["apiKey"]
                if "enabled" in inc:
                    on = bool(inc["enabled"]) and bool(key)
                else:
                    on = (bool(new_key) or prev["enabled"]) and bool(key)
            merged_engines[code] = {"enabled": on, "apiKey": key}
    else:
        # Legacy single-provider call support
        prov = (provider or "tavily").strip().lower()
        if prov not in PROVIDERS:
            raise ValueError("不支持的搜索引擎提供商")
        for code in PROVIDERS:
            merged_engines[code] = dict(existing["engines"][code])
        key = (api_key or "").strip() or existing["engines"][prov]["apiKey"]
        if enabled and not key:
            raise ValueError("请填写搜索 API Key")
        merged_engines[prov] = {"enabled": bool(enabled) and bool(key), "apiKey": key}

    clean_queries = [
        str(q).strip()[:160]
        for q in (queries if queries is not None else existing["queries"])
        if str(q).strip()
    ][:6] or list(DEFAULT_QUERIES)

    record = {
        "enabled": bool(enabled),
        "days": max(1, min(14, int(days or 3))),
        "queries": clean_queries,
        "engines": merged_engines,
        "updatedAt": int(time.time()),
    }
    p = _path(uid)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    _SEARCH_CACHE.pop((int(uid), s.now().date().isoformat()), None)
    return public_config(uid)


def clear_config(uid: int, provider: str = "") -> dict[str, Any]:
    provider = (provider or "").strip().lower()
    if provider in PROVIDERS:
        existing = load_config(uid)
        if existing:
            return save_config(
                uid,
                engines={
                    code: ({"clear": True} if code == provider else existing["engines"][code])
                    for code in PROVIDERS
                },
                queries=existing["queries"],
                days=existing["days"],
                enabled=existing["enabled"],
            )
        return public_config(uid)
    try:
        _path(uid).unlink(missing_ok=True)
    except OSError:
        pass
    _SEARCH_CACHE.pop((int(uid), s.now().date().isoformat()), None)
    return public_config(uid)


_NOISE_HOSTS = (
    "wikipedia.org",
    "edgepedia.org",
    "baike.baidu.com",
)
_ROAMING_TITLE_RE = re.compile(
    r"^(introduction to|tutorial|lecture notes|a treatise of|course\b|overview of)|"
    r"(教程|入门指南|讲义|笔记|博客|treatise)",
    re.I,
)
_LECTURE_RE = re.compile(r"学术讲座|博士生学术论坛|学术报告通知|讲座预告|主讲第")


def _normalize_result(row: dict[str, Any], provider: str) -> dict[str, Any] | None:
    link = url(row.get("url") or "")
    title = plain(row.get("title") or "")
    if not link or not title:
        return None
    host = (urlsplit(link).hostname or "").lower().removeprefix("www.")
    if any(bad in host for bad in _NOISE_HOSTS) or _LECTURE_RE.search(title):
        return None
    snippet = plain(row.get("content") or row.get("summary") or row.get("snippet") or "")
    pub = dateval(str(row.get("published_date") or row.get("datePublished") or row.get("dateLastCrawled") or ""))
    found_dois = dois(link + " " + snippet)
    arxiv_m = re.search(r"arxiv\.org/(?:abs|pdf|html)/([0-9]{4}\.[0-9]{4,5})", link, re.I)
    if not pub and arxiv_m:
        ym = arxiv_m.group(1)[:4]
        yr, mo = int("20" + ym[:2]), int(ym[2:4])
        if 2007 <= yr <= 2035 and 1 <= mo <= 12:
            pub = f"{yr:04d}-{mo:02d}-01"
    if not pub:
        dm = re.search(r"(202[0-9])[-/年.](0?[1-9]|1[0-2])[-/月.](0?[1-9]|[12][0-9]|3[01])", link + " " + snippet[:260])
        if dm:
            pub = f"{int(dm.group(1)):04d}-{int(dm.group(2)):02d}-{int(dm.group(3)):02d}"
    is_academic = bool(
        arxiv_m
        or found_dois
        or any(d in host for d in ("nature.com", "science.org", "aps.org", "acs.org", "aip.org", "sciencedirect.com", "springer.com"))
    )
    stale = False
    if pub:
        try:
            age = (dt.datetime.now(CN).date() - dt.date.fromisoformat(pub)).days
            stale = age > 45
        except ValueError:
            stale = False
    # Route undated pages, personal notes/blogs, tutorials, or older evergreen guides into "科学漫游"
    # instead of blacklisting them or mixing them into today's primary research brief.
    is_roaming = bool(
        _ROAMING_TITLE_RE.search(title)
        or (not is_academic and (not pub or stale))
        or (is_academic and stale)
    )
    if arxiv_m:
        arxiv_id = arxiv_m.group(1)
        link = f"https://arxiv.org/abs/{arxiv_id}"
        journal = f"arXiv:{arxiv_id}"
    else:
        journal = host or provider
    return {
        "type": "clue" if is_roaming else ("paper" if is_academic else "clue"),
        "topic": "paper",
        "title": title[:700],
        "url": link,
        "doi": found_dois[0] if (is_academic and found_dois and not is_roaming) else "",
        "candidates": found_dois if (not is_academic or is_roaming) else [],
        "source": f"联网检索 · {provider.upper()}",
        "journal": journal,
        "authors": "",
        "date": pub,
        "excerpt": snippet[:3000],
        "preprint": bool(arxiv_m),
        "evidence": "科学漫游" if is_roaming else ("论文摘要" if (is_academic and len(snippet) >= 120) else "联网检索"),
    }


def _query_tavily(api_key: str, query: str, days: int = 3, max_results: int = 6) -> list[dict[str, Any]]:
    time_range = "day" if days <= 1 else ("week" if days <= 7 else "month")
    r = requests.post(
        PROVIDERS["tavily"]["endpoint"],
        json={
            "api_key": api_key,
            "query": query,
            "search_depth": "basic",
            "max_results": max_results,
            "days": days,
            "time_range": time_range,
            "include_answer": False,
            "include_raw_content": False,
        },
        timeout=(6, 18),
    )
    if r.status_code in (401, 403):
        raise ValueError("Tavily API Key 无效或无权限")
    if r.status_code == 429:
        raise ValueError("Tavily 额度不足或触发限流")
    r.raise_for_status()
    data = r.json()
    return [x for x in (data.get("results") or []) if isinstance(x, dict)]


def _query_bocha(api_key: str, query: str, days: int = 3, max_results: int = 6) -> list[dict[str, Any]]:
    freshness = "oneDay" if days <= 1 else ("oneWeek" if days <= 7 else "oneMonth")
    r = requests.post(
        PROVIDERS["bocha"]["endpoint"],
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
        json={
            "query": query,
            "freshness": freshness,
            "summary": True,
            "count": max_results,
        },
        timeout=(6, 18),
    )
    if r.status_code in (401, 403):
        raise ValueError("博查 API Key 无效或无权限")
    if r.status_code == 429:
        raise ValueError("博查额度不足或触发限流")
    r.raise_for_status()
    data = r.json()
    pages = ((data.get("data") or {}).get("webPages") or {}).get("value") or []
    out = []
    for p in pages:
        if not isinstance(p, dict):
            continue
        out.append(
            {
                "title": p.get("name") or "",
                "url": p.get("url") or "",
                "content": p.get("summary") or p.get("snippet") or "",
                "datePublished": p.get("datePublished") or p.get("dateLastCrawled") or "",
            }
        )
    return out


def run_query(provider: str, api_key: str, query: str, *, days: int = 3, max_results: int = 6) -> list[dict[str, Any]]:
    provider = str(provider or "tavily").lower()
    api_key = str(api_key or "").strip()
    days = max(1, min(14, int(days or 3)))
    if not api_key:
        raise ValueError("未配置联网搜索 API Key")
    if provider == "tavily":
        raw = _query_tavily(api_key, query, days=days, max_results=max_results)
    elif provider == "bocha":
        raw = _query_bocha(api_key, query, days=days, max_results=max_results)
    else:
        raise ValueError("不支持的搜索引擎")
    items = []
    for row in raw:
        norm = _normalize_result(row, provider)
        if norm:
            items.append(norm)
    return items


def search_for_user(uid: int, *, force: bool = False) -> int:
    """Run user's bilingual queries across enabled engines (smart EN->Tavily, ZH->Bocha when both enabled)."""
    cfg = load_config(uid)
    act = active_providers(cfg)
    if not uid or not cfg or not act:
        return 0
    today = s.now().date().isoformat()
    cache_key = (int(uid), today)
    if not force and (time.monotonic() - _SEARCH_CACHE.get(cache_key, 0) < 3600):
        return 0
    queries = [str(q).strip() for q in cfg["queries"] if str(q).strip()][:6]
    days = cfg["days"]
    both = "tavily" in act and "bocha" in act
    seen_urls: set[str] = set()
    collected: list[dict[str, Any]] = []
    for q in queries:
        if both:
            targets = ["bocha"] if _HAS_CJK.search(q) else ["tavily"]
        else:
            targets = list(act)
        for prov in targets:
            api_key = cfg["engines"][prov]["apiKey"]
            try:
                for item in run_query(prov, api_key, q, days=days, max_results=6):
                    if item["url"] not in seen_urls:
                        seen_urls.add(item["url"])
                        collected.append(item)
            except Exception:
                continue
    if collected:
        with s.db() as c:
            for item in collected:
                try:
                    s.put(c, item, uid, "websearch")
                except Exception:
                    continue
    _SEARCH_CACHE[cache_key] = time.monotonic()
    return len(collected)


def test_connection(uid: int, provider: str = "") -> dict[str, Any]:
    cfg = load_config(uid)
    if not cfg:
        raise ValueError("请先保存你的联网搜索 API Key")
    prov = (provider or "").strip().lower()
    if not prov:
        act = active_providers(cfg)
        prov = act[0] if act else next((k for k in PROVIDERS if cfg["engines"][k]["apiKey"]), "")
    if prov not in PROVIDERS or not cfg["engines"][prov]["apiKey"]:
        raise ValueError(f"请先保存 {prov or '搜索引擎'} 的 API Key")
    queries = cfg["queries"] or DEFAULT_QUERIES
    if prov == "bocha":
        q = next((x for x in queries if _HAS_CJK.search(x)), queries[0])
    else:
        q = next((x for x in queries if not _HAS_CJK.search(x)), queries[0])
    t0 = time.monotonic()
    items = run_query(prov, cfg["engines"][prov]["apiKey"], q, days=cfg["days"], max_results=3)
    ms = int((time.monotonic() - t0) * 1000)
    return {
        "ok": True,
        "ms": ms,
        "provider": prov,
        "count": len(items),
        "sample": items[0]["title"][:60] if items else "",
    }
