"""Local translations for personal editions, independent of the delivery queue."""

import json

from labbrief import store as s


def load(c, day, papers):
    sources = {p["id"]: s.sha(s.pack(p)) for p in papers}
    notes = {}
    for doc, source, raw in c.execute(
        "SELECT doc,source,note FROM daily_guides WHERE period=?", (day,)
    ):
        if sources.get(doc) != source:
            continue
        try:
            note = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(note, dict) and note.get("heading"):
            notes[doc] = note
    return notes


def save(c, day, papers, notes):
    for paper in papers:
        doc = paper["id"]
        note = notes.get(doc) or notes.get(str(doc))
        if note and note.get("heading"):
            c.execute(
                "INSERT OR REPLACE INTO daily_guides(period,doc,source,note) VALUES(?,?,?,?)",
                (day, doc, s.sha(s.pack(paper)), s.pack(note)),
            )


def missing(papers, saved):
    return [p for p in papers if p["id"] not in saved or
            (p["abstract"] and not saved[p["id"]].get("abstract_zh"))][:5]
