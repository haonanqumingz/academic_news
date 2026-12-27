"""Immutable, audience-specific reading copies. No transport or model calls."""

import json

from labbrief import store as s
from labbrief.feeds.sources import SOURCES

FIELDS = (
    "id",
    "code",
    "title",
    "headline",
    "topic",
    "type",
    "date",
    "source",
    "journal",
    "url",
    "image",
    "doi",
    "evidence",
    "reason",
    "exploration",
    "actions",
    "summary",
    "private",
    "generated",
    "wx",
    "wxFeed",
)


def recorded(c, uid, period, kind):
    return (
        c.execute(
            "SELECT 1 FROM editions WHERE uid=? AND period=? AND kind=?", (uid, period, kind)
        ).fetchone()
        is not None
    )


def included(c, uid):
    return {
        doc
        for row in c.execute(
            """SELECT ids FROM deliveries WHERE uid=? AND kind='daily' AND state='preview'""",
            (uid,),
        )
        for doc in json.loads(row[0])
    }


def source_problems(c, uid):
    pref = s.rules(c, uid)
    active = s.modules(c)
    health = {r["code"]: r for r in c.execute("SELECT * FROM health")}
    problems = []
    for code, (name, topic, _, _) in SOURCES.items():
        config = pref["topics"][topic]
        if not active[code] or not active[topic] or not config["enabled"]:
            continue
        if SOURCES[code][3] == "wechat" and not config.get("clues"):
            continue
        if config["sources"] and not {
            name.casefold(),
            name.removeprefix("Crossref · ").casefold(),
        }.intersection(x.casefold() for x in config["sources"]):
            continue
        row = health.get(code)
        if not row or row["error"]:
            problems.append({"source": name, "last": row["success"] if row else None})
    return problems


def record(c, uid, kind, at, items, mode, dedupe_note="", rejected_notes=None, roaming_notes=None):
    rows = []
    for item in items:
        entry = {key: item[key] for key in FIELDS if key in item}
        if not item.get("summary") or item.get("wx"):
            entry["excerpt"] = item["excerpt"][:260]
        rows.append(entry)
    problems = source_problems(c, uid) if kind == "daily" else []
    period = at.date().isoformat()
    c.execute(
        "INSERT INTO editions VALUES(?,?,?,?,?,?,?,?)",
        (
            uid,
            period,
            kind,
            at.strftime("%H:%M"),
            s.stamp(),
            mode,
            s.pack(rows),
            s.pack(problems),
        ),
    )
    if dedupe_note or rejected_notes or roaming_notes:
        c.execute(
            "INSERT OR REPLACE INTO edition_notes(uid,period,kind,dedupe_note,rejected_notes,roaming_notes) VALUES(?,?,?,?,?,?)",
            (
                uid,
                period,
                kind,
                str(dedupe_note or "")[:400],
                s.pack(rejected_notes or []),
                s.pack(roaming_notes or []),
            ),
        )


def latest_daily(c, uid, docs=None):
    row = c.execute(
        "SELECT period FROM editions WHERE uid=? AND kind='daily' ORDER BY period DESC LIMIT 1",
        (uid,),
    ).fetchone()
    if not row:
        return None
    try:
        return read(c, uid, row[0], "daily", docs=docs)
    except ValueError:
        return None


def issue_number(c, uid, period):
    row = c.execute(
        "SELECT COUNT(*) FROM editions WHERE uid=? AND kind='daily' AND period<=?",
        (uid, period),
    ).fetchone()
    return int(row[0]) if row else 1


def index(c, uid):
    rows = [
        dict(r)
        for r in c.execute(
            """
        SELECT period,kind,scheduled,created,mode,json_array_length(entries) AS total,
               json_array_length(problems) AS warnings
        FROM editions WHERE uid=? ORDER BY period DESC,scheduled DESC LIMIT 60""",
            (uid,),
        )
        if r["kind"] == "daily" or s.enabled(c, "weekly")
    ]
    daily_periods = sorted({r["period"] for r in rows if r["kind"] == "daily"})
    num_map = {p: i + 1 for i, p in enumerate(daily_periods)}
    for r in rows:
        if r["kind"] == "daily":
            r["issueNumber"] = num_map.get(r["period"], 1)
    return rows


def read(c, uid, period, kind, docs=None):
    row = c.execute(
        "SELECT * FROM editions WHERE uid=? AND period=? AND kind=?", (uid, period, kind)
    ).fetchone()
    if not row or (kind == "weekly" and not s.enabled(c, "weekly")):
        raise ValueError("本期不存在或不可见")
    visible = docs if docs is not None else s.visible(c, uid)
    entries = json.loads(row["entries"])
    allowed = [x for x in entries if x["id"] in visible and s.enabled(c, x["topic"])]
    note = c.execute(
        "SELECT dedupe_note, rejected_notes, roaming_notes FROM edition_notes WHERE uid=? AND period=? AND kind=?",
        (uid, period, kind),
    ).fetchone()
    return dict(
        period=period,
        kind=kind,
        issueNumber=issue_number(c, uid, period) if kind == "daily" else None,
        scheduled=row["scheduled"],
        created=row["created"],
        mode=row["mode"],
        problems=json.loads(row["problems"]),
        entries=allowed,
        hidden=len(entries) - len(allowed),
        dedupeNote=note["dedupe_note"] if note else "",
        rejectedNotes=json.loads(note["rejected_notes"]) if note else [],
        roamingNotes=json.loads(note["roaming_notes"]) if (note and note["roaming_notes"]) else [],
    )
