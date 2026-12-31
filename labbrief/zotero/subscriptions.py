"""Local Zotero keyword suggestions. Only explicitly opted-in profiles may extend public searches."""
import datetime as dt
import json
from threading import Lock

from labbrief import store as s
from labbrief.feeds.sources import topic_terms
from labbrief.zotero import zotero_learning

lock = Lock()


def suggestions(profile):
    """Prefer specific, repeated phrases over their equally frequent constituent words."""
    terms = profile.get("recent", []) + profile.get("terms", [])
    result = []
    for term in terms:
        valid = topic_terms([term["name"]])
        if not valid:
            continue
        name = valid[0]
        if any(name.casefold() in other["name"].casefold().split()
               and other["count"] >= term["count"] and " " in other["name"] for other in terms):
            continue
        if any(name.casefold() == item["name"].casefold() for item in result):
            continue
        result.append(dict(name=name, count=term["count"]))
    return result


def changes(c):
    state = s.learning_state(c)
    if not state["enabled"]:
        return {}
    profile = state["active"]
    existing = {v.casefold() for v in s.rules(c, 1)["topics"]["paper"]["any"]}
    return dict(pending=sum(w.casefold() not in existing for w in profile.get("pending", [])),
                added=profile.get("added", []), unavailable=bool(profile.get("unavailable")))


def configure(profile, mode):
    profile["directions"] = suggestions(profile)
    profile["watch"] = mode
    profile["pending"] = []
    profile["added"] = []
    profile["checked"] = s.stamp()
    profile.pop("unavailable", None)


def _update(c, old, new):
    mode = old["watch"]
    configure(new, mode)
    new["learnedAt"] = new["checked"]
    prefs = s.rules(c, 1)
    paper = prefs["topics"]["paper"]
    key = lambda word: word.strip().casefold()
    used = {key(word) for word in paper["any"] + paper["must"] + paper["exclude"]}
    previous = {key(item["name"]) for item in old.get("directions", suggestions(old))}
    pending = {key(word) for word in old.get("pending", [])}
    # Keep outstanding suggestions visible across quiet weeks even outside the overall top 16.
    current = {key(item["name"]) for item in new["directions"]}
    new["directions"].extend(item for item in old.get("directions", [])
                             if key(item["name"]) in pending - current - used)
    new["directions"] = new["directions"][:32]
    for item in new["directions"]:
        name = item["name"]
        k = key(name)
        if k in used or (k in previous and k not in pending):
            continue
        # Only new, recurring phrases can expand a subscription. Keep custom query lists intact.
        if (mode == "append" and k not in previous and item["count"] >= 3
                and (" " in name or any("\u4e00" <= ch <= "\u9fff" for ch in name) and len(name) >= 4)
                and len(new["added"]) < 3 and len(paper["any"]) < 80
                and not any(key(word) in k for word in paper["exclude"] if word.strip())):
            paper["any"].append(name)
            new["added"].append(name)
        else:
            new["pending"].append(name)
    if new["added"]:
        s.save_rules(c, 1, prefs)
    return new


def refresh_due():
    """Run outside the morning job. A disconnected client never erases a working snapshot."""
    if not s.PERSONAL or not lock.acquire(blocking=False):
        return
    try:
        with s.db() as c:
            row = c.execute("SELECT profile FROM zotero_profile WHERE uid=1 AND enabled=1").fetchone()
            if not row:
                return
            old = json.loads(row[0])
        if old.get("watch") not in ("review", "append"):
            return
        when = old.get("checked")
        period = dt.timedelta(minutes=30) if old.get("unavailable") else dt.timedelta(days=7)
        if when and s.now() < dt.datetime.fromisoformat(when) + period:
            return
        try:
            since = old.get("newest")
            profile = zotero_learning.learn(old["collection"], **({"since": since} if since else {}))
        except ValueError:
            profile = None
        with s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("SELECT 1 FROM zotero_profile WHERE uid=1 AND enabled=1 AND profile=?",
                             (row[0],)).fetchone():
                return
            if profile is None:
                profile = dict(old, unavailable=True, checked=s.stamp())
            else:
                profile = _update(c, old, profile)
            c.execute("UPDATE zotero_profile SET profile=? WHERE uid=1", (s.pack(profile),))
    finally:
        lock.release()
