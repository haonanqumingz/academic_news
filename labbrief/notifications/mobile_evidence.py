"""Read-only public evidence for the personal WeChat daily edition."""

import html
import json
import re
import unicodedata
from urllib.parse import unquote

from labbrief import store as s


# Editions omit has_private and may predate the reader's latest actions.
_PUBLIC = """
    SELECT e.source,e.payload FROM evidence e WHERE e.doc=? AND e.owner=0
      AND NOT EXISTS (SELECT 1 FROM evidence p WHERE p.doc=e.doc AND p.owner IS NOT 0)
      AND NOT EXISTS (SELECT 1 FROM activities a WHERE a.doc=e.doc AND a.uid=1
                      AND a.kind IN ('dismiss','read'))
    ORDER BY e.source
"""
_SECRET = re.compile(
    r"SCT[\w-]{8,}|\b(?:sk-|tvly-|ghp_)[\w-]{6,}|\bbearer\s+\S+"
    r"|(?:sendkey|api[ _-]?key|token|password|secret|sessionid|密钥|密码|口令)\s*[:=/]",
    re.I,
)
_HOST = re.compile(r"(?<![a-z0-9-])[a-z0-9][a-z0-9-]{0,62}\.[a-z]{2,}(?![a-z0-9-])", re.I)
_UNSAFE = re.compile(
    r"://|@|www\.|localhost|\b(?:\d{1,3}\.){3}\d{1,3}\b"
    r"|(?:https?|ftp|file|mailto|javascript|vbscript):|data:(?:text|image)/|%[0-9a-f]{2}"
    r"|[a-z]:[\\/]|\\\\|(?:^|[\s(])(?:~|\.{1,2})?/\S"
    r"|/(?:home|users|mnt|tmp|var|root|private)/"
    r"|<[/!?a-z][^>]*>|\]\s*\(|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f"
    r"\u200b-\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]",
    re.I,
)


def _text(value, key):
    if not isinstance(value, str):
        return ""
    check = unicodedata.normalize("NFKC", html.unescape(unquote(value)))
    if (key and key in check.casefold()) or any(p.search(check) for p in (_SECRET, _UNSAFE, _HOST)):
        return ""
    return " ".join(value.split())


def _eligible(item):
    return (
        isinstance(item, dict) and s.reading_paper(item)
        and not any(item.get(k) for k in ("private", "has_private", "blocked", "archivedFeed"))
        and isinstance(item.get("doi", ""), str) and isinstance(item.get("url", ""), str)
    )


def _matches(c, doc, title, link, link_for):
    for code, raw in c.execute(_PUBLIC, (doc,)):
        source = s.SOURCES.get(code)
        if not source or source[1] != "paper" or source[3] == "wechat":
            continue
        try:
            original = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not _eligible(original) or original.get("generated"):
            continue
        if str(original.get("source", "")).startswith("联网检索"):
            continue
        if original.get("title") == title and link_for(original) == link:
            yield original


def public_papers(c, items, key, link_for):
    """Preserve edition order, using only matched public rows for outbound content."""
    papers, seen = [], set()
    key = key.casefold()
    for item in items:
        if not _eligible(item) or item.get("private") is not False:
            continue
        doc = item.get("id")
        if type(doc) is not int or not 0 < doc < 2**63:
            continue
        activity = item.get("activity") or {}
        if not isinstance(activity, dict) or activity.get("dismiss") or activity.get("read"):
            continue
        title = _text(item.get("title"), key)
        link = link_for(item)
        if not title or not link or (key and key in link.casefold()) or _SECRET.search(unquote(link)):
            continue
        # Dotted DOI suffixes such as j.materials.123 resemble bare host names.
        if _UNSAFE.search(item.get("doi", "")):
            continue

        # The same paper can have feed metadata and a separately collected abstract.
        # Keep all displayed fields on a single verified row, preferring an abstract.
        refs = {link.casefold()}
        best, best_rank = None, ()
        for row in _matches(c, doc, item["title"], link, link_for):
            if alias := link_for({"url": row.get("url", "")}):
                refs.add(alias.casefold())
            abstract = _text(row.get("excerpt"), key) if row.get("evidence") == "论文摘要" else ""
            date = re.fullmatch(r"([12][0-9]{3})(?:-[0-9]{2}){0,2}", str(row.get("date", "")))
            candidate = dict(
                id=doc, title=title, link=link, journal=_text(row.get("journal"), key),
                year=date[1] if date else "", authors=_text(row.get("authors"), key), abstract=abstract,
            )
            rank = (len(abstract), sum(bool(candidate[k]) for k in ("journal", "year", "authors")))
            if rank > best_rank:
                best, best_rank = candidate, rank
        if best is None or seen.intersection(refs):
            continue
        seen.update(refs)
        # Stored tags may include imported keywords. Use the built-in taxonomy only.
        best["tags"] = s.tags({"title": title, "excerpt": best["abstract"]})
        papers.append(best)
    return papers
