"""Read-only public evidence for the personal WeChat daily edition."""

import datetime as dt
import html
import json
import re
import unicodedata
from urllib.parse import parse_qs, unquote, urlsplit

from labbrief import store as s
from labbrief.feeds import ai4mat, chip_wechat, research_wechat, weread_feed, wxfeeds


# Editions omit has_private and may predate the reader's latest actions.
_PUBLIC = """
    SELECT e.source,e.payload FROM evidence e WHERE e.doc=? AND e.owner=0
      AND NOT EXISTS (SELECT 1 FROM evidence p WHERE p.doc=e.doc AND p.owner IS NOT 0)
      AND NOT EXISTS (SELECT 1 FROM activities a WHERE a.doc=e.doc AND a.uid=1
                      AND (a.kind='dismiss' OR (a.kind='read' AND ?=0)))
    ORDER BY e.source
"""
_SECRET = re.compile(
    r"SCT[\w-]{8,}|\b(?:sk-|tvly-|ghp_|wrk-)[\w-]{6,}|\bbearer\s+\S+"
    r"|\bwr_(?:skey|vid|rt)\s*="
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


def _post_sources(c, item, subscriptions):
    """A private document can qualify only through its own active public feed."""
    doc = item["id"]
    if item.get("private") is False:
        for code, raw in c.execute(_PUBLIC, (doc, False)):
            source = s.SOURCES.get(code)
            if source and source[3] == "wechat" and source[1] == "paper" and s.enabled(c, code):
                yield code, source[0], raw
        return

    feed = item.get("wxFeed")
    if subscriptions is not True or item.get("private") is not True or not isinstance(feed, str):
        return
    row = c.execute("""
        SELECT w.name, e.payload, w.success FROM wx_subs w
        JOIN evidence e ON e.owner=w.uid AND e.source='wx:'||w.feed
        WHERE w.uid=1 AND w.active AND w.topic='paper' AND w.feed=? AND e.doc=?
          AND NOT EXISTS (SELECT 1 FROM evidence x WHERE x.doc=e.doc
                          AND (x.owner IS NOT e.owner OR x.source IS NOT e.source))
          AND NOT EXISTS (SELECT 1 FROM activities a WHERE a.doc=e.doc AND a.uid=1
                          AND a.kind IN ('read','dismiss'))
    """, (feed, doc)).fetchone()
    if not row:
        return
    name, raw, success = row
    if weread_feed.FEED.fullmatch(feed):
        if not success:
            return
    elif feed.startswith("rss-"):
        saved = c.execute("SELECT url FROM personal_wx_rss WHERE feed=?", (feed,)).fetchone()
        if not saved or feed != "rss-" + s.sha(saved[0])[:32]:
            return
    elif wxfeeds.ID.fullmatch(feed):
        if name != wxfeeds.catalog().get(feed):
            return
    elif name != (ai4mat.NAME if feed == ai4mat.KEY else research_wechat.INDEX_NAMES.get(feed)):
        return
    yield feed, name, raw


def public_posts(c, day, key, *, subscriptions=False, for_guides=False):
    """Recheck public RSS provenance after connecting. Never return excerpts or private fields."""
    from labbrief.recommendations import editor

    if not s.PERSONAL or not s.enabled(c, "paper"):
        return []
    pref, active = s.rules(c, 1), s.modules(c)
    rule = pref["topics"]["paper"]
    if not rule["enabled"] or not rule.get("clues"):
        return []
    edition = c.execute("SELECT entries FROM editions WHERE uid=1 AND kind='daily' AND period=?",
                        (day,)).fetchone()
    if not edition:
        return []
    votes = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='wx_post_votes'").fetchone()
    posts, seen = [], set()
    for item in json.loads(edition[0]):
        if (not isinstance(item, dict) or item.get("wx") is not True
                or item.get("type") != "clue" or item.get("topic") != "paper"
                or any(item.get(k) for k in ("blocked", "archivedFeed", "has_private"))):
            continue
        doc = item.get("id")
        if type(doc) is not int or not 0 < doc < 2**63:
            continue
        if c.execute("SELECT 1 FROM wx_marks WHERE uid=1 AND doc=? AND hide=1", (doc,)).fetchone():
            continue
        if votes and c.execute("SELECT 1 FROM wx_post_votes WHERE doc=? AND vote<0", (doc,)).fetchone():
            continue
        title = _text(item.get("title"), key.casefold())
        link = wxfeeds.article_link(item.get("url"))
        if (not title or not link or (key and key.casefold() in link.casefold())
                or _SECRET.search(unquote(link)) or wxfeeds.ad_reason(title)
                or title in seen or link in seen):
            continue
        date = item.get("date")
        if not wxfeeds.recent_post(date, dt.date.fromisoformat(day)):
            continue
        for code, name, raw in _post_sources(c, item, subscriptions):
            label = _text(name, key.casefold())
            if not label or name != item.get("source"):
                continue
            if code in chip_wechat.IDS and parse_qs(urlsplit(link).query).get("__biz") != [chip_wechat.IDS[code]]:
                continue
            try:
                original = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if (not isinstance(original, dict) or original.get("type") != "clue"
                    or original.get("topic") != "paper" or original.get("source") != name
                    or not isinstance(original.get("excerpt"), str)
                    or original.get("title") != item["title"] or original.get("date") != date
                    or wxfeeds.article_link(original.get("url")) != link):
                continue
            if match := weread_feed.FEED.fullmatch(code):
                if (original.get("evidence") != weread_feed.EVIDENCE or original["url"] != link
                        or wxfeeds.weread_link("MP_WXS_" + match[1], link) != link):
                    continue
            # The user may have changed their interests since the issue was prepared.
            if not editor.match(dict(original, wx=True, wxFeed=code, followed=item["private"]), pref, active)[0]:
                continue
            when = "转载于 " + date if code == ai4mat.KEY else date
            post = dict(title=title, source=label, date=when, link=link)
            if for_guides and match:
                post["book_id"] = "MP_WXS_" + match[1]
            posts.append(post)
            seen.update((title, link))
            break
        if len(posts) == 2:
            break
    return posts


def _matches(c, doc, title, link, link_for, include_read, filters, catalog):
    from labbrief.recommendations import editor

    for code, raw in c.execute(_PUBLIC, (doc, include_read)):
        if code == "openalex-related":
            code = "openalex"
        source = catalog.get(code)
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
        if original.get("title") != title or link_for(original) != link:
            continue
        if filters:
            prefs, active = filters
            if not active.get(code):
                continue
            # Use only the active public record for both matching and rendering.
            # The issue already passed project ranking. Do not rerank it or
            # apply its own cooldown when checking the reader's current filters.
            current = dict(original, sources=[original.get("source", "")])
            if not editor.match(current, prefs, active, project=True)[0]:
                continue
        yield original


def public_papers(c, items, key, link_for, *, include_read=False, recheck=False, limit=True):
    """Use matched public rows only. Already-read rows are for local display only."""
    papers, seen = [], set()
    catalog = s.source_catalog(c)
    filters = (s.rules(c, 1), s.modules(c)) if recheck else None
    key = key.casefold()
    for item in items:
        if not _eligible(item) or item.get("private") is not False:
            continue
        doc = item.get("id")
        if type(doc) is not int or not 0 < doc < 2**63:
            continue
        activity = item.get("activity") or {}
        if not isinstance(activity, dict) or activity.get("dismiss") or (activity.get("read") and not include_read):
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
        for row in _matches(c, doc, item["title"], link, link_for, include_read, filters, catalog):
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
    return papers[:filters[0]["topics"]["paper"]["limit"]] if filters and limit else papers
