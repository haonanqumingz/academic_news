"""Portable personal data only. Never replace the live WAL database or import credentials."""

import datetime as dt
import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from labbrief import __version__, store as s
from labbrief.feeds import github_digest


# Parents first. This list deliberately excludes session tokens, machine-specific
# paths, scheduled work, delivery state, credentials and all group administration.
TABLES = (
    "prefs", "switches", "docs", "evidence", "links", "activities", "summaries",
    "research_projects", "paper_projects", "paper_ratings", "zotero_profile",
    "journal_subscriptions", "personal_wx_rss", "wx_subs", "wx_marks", "wx_post_votes",
    "ablesci_checkins", "ablesci_requests", "editions", "doc_images", "push_memory",
    "curations", "edition_notes", "daily_guides", "library_guides", "github_settings", "github_cache",
)
_NAME = re.compile(r"LabBrief-[0-9]{8}-[0-9]{6}-[0-9]{6}(-auto)?-([0-9a-f]{16})\.sqlite3")
_INVALID = "备份文件损坏、已变更或版本不兼容，当前资料未修改。"

# The desktop app has one event loop. Register scheduled tasks before they can
# dispatch network or model work, including detached GitHub refreshes.
restoring = False
_tasks = set()


def track(job):
    _tasks.add(job)
    job.add_done_callback(_tasks.discard)


def working():
    return any(not task.done() for task in _tasks)


def directory():
    if not s.PERSONAL:
        raise ValueError("仅个人版可使用本地备份。")
    return s.DATA / "backups"


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()[:16]


def _open(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def _check(db):
    if db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError(_INVALID)


def _counts(c):
    return dict(documents=c.execute("SELECT count(*) FROM docs").fetchone()[0],
                marked=c.execute("SELECT count(DISTINCT doc) FROM activities WHERE uid=1").fetchone()[0],
                projects=c.execute("SELECT count(*) FROM research_projects").fetchone()[0])


def _summary(db, path):
    version, created, reason = db.execute(
        "SELECT version, created, reason FROM backup_info WHERE format=1 AND mode='personal'"
    ).fetchone()
    return dict(name=path.name, version=version, created=dt.datetime.fromisoformat(created).isoformat(),
                automatic=reason == "restore", size=path.stat().st_size, **_counts(db))


def inventory():
    folder = directory()
    items = []
    for path in sorted(folder.glob("LabBrief-*.sqlite3"), reverse=True):
        if not _NAME.fullmatch(path.name) or not path.is_file() or path.is_symlink():
            continue
        try:
            with closing(_open(path)) as db:
                items.append(_summary(db, path))
        except (sqlite3.Error, OSError, TypeError, ValueError):
            items.append(dict(name=path.name, invalid=True))
    with s.db() as c:
        return dict(items=items, current=_counts(c), folder=str(folder))


def _copy(src, dst, table):
    rows = src.execute("SELECT * FROM " + table)
    params = ",".join("?" for _ in rows.description)
    dst.executemany(f"INSERT INTO {table} VALUES({params})", rows)


def _schema(db):
    return dict(db.execute("SELECT name,sql FROM sqlite_schema WHERE type='table'"))


def _snapshot(c, *, automatic):
    """Copy an existing read transaction, including committed rows still in WAL."""
    folder = directory()
    folder.mkdir(parents=True, exist_ok=True)
    now = s.now()
    schema = _schema(c)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        temp = Path(tmp) / "snapshot.sqlite3"
        with closing(sqlite3.connect(temp)) as out:
            with out:
                out.execute("PRAGMA foreign_keys=ON")
                out.execute("CREATE TABLE backup_info(format INTEGER,mode TEXT,version TEXT,created TEXT,reason TEXT)")
                out.execute("INSERT INTO backup_info VALUES(1,'personal',?,?,?)",
                            (__version__, now.isoformat(timespec="seconds"), "restore" if automatic else "manual"))
                # Foreign keys in the user-owned tables need the local owner, never their login data.
                out.execute("CREATE TABLE users(id INTEGER PRIMARY KEY)")
                out.execute("INSERT INTO users VALUES(1)")
                for table in TABLES:
                    out.execute(schema[table])
                    _copy(c, out, table)
            _check(out)
        kind = "-auto" if automatic else ""
        path = folder / f"LabBrief-{now:%Y%m%d-%H%M%S-%f}{kind}-{_digest(temp)}.sqlite3"
        if path.exists():
            raise ValueError("备份文件已存在，请稍后重试。")
        temp.rename(path)
    return path.name


def reset_subscriptions():
    """Reset subscription choices atomically. Leave archived reading and service credentials alone."""
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if c.execute("SELECT 1 FROM mobile_outbox WHERE due<>''").fetchone():
            raise ValueError("请等晨报发送结束后再重置。")
        name = _snapshot(c, automatic=True)
        c.execute("DELETE FROM switches")
        c.execute("INSERT INTO switches VALUES('topic_search',1)")
        s.init_switches(c)
        c.execute("INSERT OR IGNORE INTO switches SELECT 'journal-' || issn,0 FROM journal_subscriptions")
        c.executemany("INSERT OR REPLACE INTO switches VALUES(?,1)",
                      [("adaptive",), ("semantic",), ("explore",)])
        s.fresh_rules(c)
        c.execute("UPDATE wx_subs SET active=0 WHERE uid=1")
        c.execute("UPDATE zotero_profile SET enabled=0 WHERE uid=1")
        c.execute("DELETE FROM curations WHERE uid=1 AND period=?", (s.now().date().isoformat(),))
        return name


def create():
    with s.db() as c:
        c.execute("BEGIN")
        return _snapshot(c, automatic=False)


def _validate(src, current):
    # Only use SQL from the running app's database. Never run an imported schema.
    schema, expected = _schema(src), _schema(current)
    if any(table not in schema or schema[table] != expected[table] for table in TABLES):
        raise ValueError(_INVALID)
    if src.execute("SELECT 1 FROM sqlite_schema WHERE type IN ('trigger','view')").fetchone():
        raise ValueError(_INVALID)
    _check(src)
    if (src.execute("SELECT id FROM users").fetchall() != [(1,)] or
            src.execute("SELECT uid FROM prefs").fetchall() != [(1,)]):
        raise ValueError(_INVALID)
    for table, column in (("prefs", "value"), ("evidence", "payload"), ("github_settings", "config"),
                          ("zotero_profile", "profile"), ("daily_guides", "note"), ("library_guides", "note")):
        for (raw,) in src.execute(f"SELECT {column} FROM {table}"):
            if not isinstance(json.loads(raw), dict):
                raise ValueError(_INVALID)
    rules = s.rules(src, 1)
    dt.time.fromisoformat(rules["time"])
    dt.time.fromisoformat(rules["week_time"])


def _replace(c, src):
    current = s.rules(c, 1)
    github = github_digest.settings(c)
    # Content keys survive a change of document IDs. Keep paid results and prior
    # attempts without reviving work that had only been queued.
    c.execute("""INSERT OR IGNORE INTO guide_history(content,note)
                 SELECT content,NULL FROM library_jobs WHERE state!='waiting'""")
    for table in ("daily_guides", "library_guides"):
        c.execute(f"""INSERT OR REPLACE INTO guide_history(content,note)
                      SELECT source,note FROM {table} WHERE source LIKE 'text:%'""")
    c.execute("DELETE FROM library_jobs")
    c.execute("DELETE FROM mobile_outbox")
    c.execute("DELETE FROM health")
    for table in reversed(TABLES):
        c.execute("DELETE FROM " + table)
    for table in TABLES:
        _copy(src, c, table)
    c.execute("""UPDATE library_auto SET last_doc=(SELECT coalesce(max(id),0) FROM docs),
                 revision=revision+1 WHERE id=1""")
    # A backup cannot authorize paid processing or start sending public reading seeds.
    profile = s.learning_state(c)["active"]
    if profile and profile.get("watch") in ("review", "append"):
        profile["watch"] = "off"
        c.execute("UPDATE zotero_profile SET profile=? WHERE uid=1", (s.pack(profile),))
    prefs = s.rules(c, 1)
    changed = False
    for key in ("smart_curate", "week_ai", "track_citations", "find_similar"):
        if prefs.get(key) and not current.get(key):
            prefs[key] = False
            changed = True
    if changed:
        s.save_rules(c, 1, prefs)
    c.execute("UPDATE switches SET enabled=0 WHERE code IN ('delivery','bot','summary')")
    restored = github_digest.settings(c)
    if restored != github:
        github_digest.configure(c, weekly=restored["weekly"], repos=restored["repos"], mode=restored["mode"],
                                mobile=restored["mobile"] and github["mobile"],
                                introductions=restored["introductions"] and github["introductions"])
        result = github_digest.settings(c)
        if result["mobile"] and github["nextWeekly"] > result["nextWeekly"]:
            result["nextWeekly"] = github["nextWeekly"]
            c.execute("UPDATE github_settings SET config=? WHERE id=1", (s.pack(result),))
    _check(c)


def restore(name):
    match = _NAME.fullmatch(name)
    if not match:
        raise ValueError("请选择研讯创建的个人备份。")
    folder = directory()
    path = folder / name
    if not path.is_file() or path.is_symlink():
        raise ValueError("未找到原备份，请重新选择。")
    # Validate and read the very same isolated bytes, even if a backup is moved
    # or changed between the preview and the confirmation.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        copy = Path(tmp) / "restore.sqlite3"
        shutil.copyfile(path, copy)
        if _digest(copy) != match[2]:
            raise ValueError(_INVALID)
        with closing(_open(copy)) as src, s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM mobile_outbox WHERE due<>''").fetchone():
                raise ValueError("晨报正在等待发送，请在推送结束后恢复。")
            try:
                _summary(src, path)
                _validate(src, c)
            except (sqlite3.Error, KeyError, TypeError, AttributeError, ValueError) as exc:
                raise ValueError(_INVALID) from exc
            rollback = _snapshot(c, automatic=True)
            _replace(c, src)
    return rollback
