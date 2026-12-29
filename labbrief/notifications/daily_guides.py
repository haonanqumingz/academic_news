"""Local translations for public papers, independent of the delivery queue."""

import json
from itertools import chain

from labbrief import store as s


def content_key(paper):
    """The translated material is independent of the feed, journal and author metadata."""
    return "text:" + s.sha(s.pack([" ".join(paper[k].split()) for k in ("title", "abstract")]))


def load(c, day, papers):
    """Reuse only after the caller verified the current public evidence."""
    sources = {p["id"]: s.sha(s.pack(p)) for p in papers}
    by_text = {}
    for paper in papers:
        by_text.setdefault(content_key(paper), []).append(paper["id"])
    notes = {}
    if not sources:
        return notes
    library = c.execute("SELECT doc,source,note FROM library_guides")
    daily = c.execute("SELECT doc,source,note FROM daily_guides ORDER BY period DESC")
    if day is None:
        rows = chain(library, daily)
    else:
        edition = c.execute("SELECT doc,source,note FROM daily_guides WHERE period=?", (day,))
        rows = chain(edition, library, daily)
    if s.PERSONAL:
        rows = chain(rows, c.execute("SELECT NULL,content,note FROM guide_history WHERE note IS NOT NULL"))
    for doc, source, raw in rows:
        # Pre-1.4 rows are bound to a specific public record including its metadata.
        matches = by_text.get(source) or ([doc] if sources.get(doc) == source else [])
        if not matches:
            continue
        try:
            note = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(note, dict) and note.get("heading"):
            for target in matches:
                if target not in notes or (note.get("abstract_zh") and not notes[target].get("abstract_zh")):
                    notes[target] = note
    return notes


def save(c, day, papers, notes):
    for paper in papers:
        doc = paper["id"]
        note = notes.get(doc) or notes.get(str(doc))
        if note and note.get("heading"):
            source = content_key(paper)
            c.execute("DELETE FROM library_jobs WHERE content=?", (source,))
            if day is None:
                c.execute("INSERT OR REPLACE INTO library_guides(doc,source,note) VALUES(?,?,?)",
                          (doc, source, s.pack(note)))
                continue
            c.execute(
                "INSERT OR REPLACE INTO daily_guides(period,doc,source,note) VALUES(?,?,?,?)",
                (day, doc, source, s.pack(note)),
            )


def missing(papers, saved):
    return [p for p in papers if p["id"] not in saved or
            (p["abstract"] and not saved[p["id"]].get("abstract_zh"))][:5]
