"""Personal, opt-in article notes. Never store the article text or raw model responses."""

import json
import sqlite3

from labbrief import store as s
from labbrief.feeds import post_content
from labbrief.notifications import mobile_evidence, post_review


def _fingerprint(post, words):
    return s.sha(s.pack([post["link"], post["title"], post["source"], sorted(set(words))]))


def _missing(c, posts, words, today):
    left = 2 - c.execute("SELECT count(*) FROM post_guides WHERE attempted=?", (today,)).fetchone()[0]
    result = {}
    for post in posts[:2]:
        if len(result) >= left:
            break
        fingerprint = _fingerprint(post, words)
        if not c.execute("""SELECT 1 FROM post_guides WHERE fingerprint=?
                          AND (attempted=? OR note IS NOT NULL)""", (fingerprint, today)).fetchone():
            result[fingerprint] = post
    return result


def generate(select, key):
    """Recheck selection and consent after I/O, reserve the day's cost before the API call."""
    today = s.now().date().isoformat()
    with s.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS post_guides(
                  fingerprint TEXT PRIMARY KEY, attempted TEXT NOT NULL, note TEXT)""")
        posts, words = select(c)
        missing = _missing(c, posts, words, today)
    if not missing:
        return
    texts = post_content.selected(list(missing.values()))
    if not texts:
        return
    batch = {}
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        posts, words = select(c)
        if today != s.now().date().isoformat():
            return
        for fingerprint, post in _missing(c, posts, words, today).items():
            if post != missing.get(fingerprint):
                continue
            text = mobile_evidence._text(texts.get(post["link"]), key.casefold())
            if len(text) < 60:
                continue
            c.execute("INSERT OR REPLACE INTO post_guides VALUES(?,?,NULL)", (fingerprint, today))
            batch[fingerprint] = dict(post, text=text)
    if not batch:
        return
    notes = post_review.review(list(batch.values()), words)
    with s.db() as c:
        for fingerprint, post in batch.items():
            note = post_review.validate_note(notes.get(post["link"]))
            if note and all(mobile_evidence._text(value, key.casefold()) for value in note.values()):
                c.execute("UPDATE post_guides SET note=? WHERE fingerprint=? AND attempted=?",
                          (s.pack(note), fingerprint, today))


def attach(c, posts, words, key):
    """Only add validated notes to articles still eligible at final send time."""
    result = []
    for post in posts:
        try:
            row = c.execute("SELECT note FROM post_guides WHERE fingerprint=?",
                            (_fingerprint(post, words),)).fetchone()
            note = post_review.validate_note(json.loads(row[0])) if row and row[0] else {}
            if note and all(mobile_evidence._text(value, key.casefold()) for value in note.values()):
                post = dict(post, guide=note)
        except (sqlite3.Error, ValueError, TypeError):
            pass
        result.append(post)
    return result
