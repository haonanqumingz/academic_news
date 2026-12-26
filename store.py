"""SQLite ownership boundary. Every view is derived from visible source rows."""

import datetime as dt
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from labris import dois, key, url
from sources import CN, SOURCES, tags

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv("LAB_HOME", ROOT / "runtime")).resolve()
DEMO = os.getenv("LAB_MODE", "demo") == "demo"
if os.getenv("LAB_MODE", "demo") not in ("demo", "team"):
    raise RuntimeError("LAB_MODE 应为 demo 或 team")
DB = DATA / ("demo.sqlite3" if DEMO else "team.sqlite3")
TOPICS = {"paper": "专业论文", "ai": "AI 新闻"}
FEATURES = ["ris", "manual", "favorites", "weekly", "summary", "delivery", "bot"] + list(TOPICS)
GROUP = 0
NOTES = json.loads((ROOT / "examples" / "notes.json").read_text("utf-8")) if DEMO else {}


def now():
    return dt.datetime.now(CN)


def stamp():
    return now().isoformat(timespec="seconds")


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def pack(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


@contextmanager
def db():
    DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    try:
        with c:
            yield c
    finally:
        c.close()


DEFAULT_PROFILE = (
    "材料计算领域，侧重机器学习力场（MLFF / MLIP / 原子间势）、分子动力学与第一性原理的方法与开发方向。"
    "选文偏好：1）优先关注已被高校新闻稿、学术媒体或专业公众号主动报道解读过的重磅成果（经人工筛选，可读性与影响力高）及顶刊正式发表；"
    "2）同样重视 arXiv 最新一手预印本中的新架构、新训练/蒸馏/主动学习范式、推理加速、表征复用与权威综述；"
    "3）尽量减少纯应用导向或冷门小众体系。篇数不固定，按当天实际质量自主决定，宁缺毋滥。"
)


def default_rules():
    return dict(
        time="08:00",
        daily=True,
        weekly=False,
        week_day=6,
        week_time="20:00",
        week_ai=False,
        skip_group=False,
        cards=False,
        smart_curate=True,
        profile="",
        topics={
            t: dict(enabled=True, any=[], must=[], exclude=[], sources=[], limit=5, preprints=False)
            for t in TOPICS
        },
    )


def rules(c, uid):
    row = c.execute("SELECT value FROM prefs WHERE uid=?", (uid,)).fetchone()
    base = default_rules()
    if not row:
        return base
    saved = json.loads(row[0])
    merged = {**base, **saved}
    saved_topics = saved.get("topics") if isinstance(saved.get("topics"), dict) else {}
    merged["topics"] = {t: {**base["topics"][t], **saved_topics.get(t, {})} for t in TOPICS}
    return merged


def save_rules(c, uid, value):
    c.execute("INSERT OR REPLACE INTO prefs VALUES(?,?)", (uid, pack(value)))


def modules(c):
    return {r[0]: bool(r[1]) for r in c.execute("SELECT code,enabled FROM switches")}


def enabled(c, code):
    row = c.execute("SELECT enabled FROM switches WHERE code=?", (code,)).fetchone()
    return bool(row and row[0])


def can_deliver(c, uid):
    if DEMO or os.getenv("LAB_SEND") != "1" or not enabled(c, "delivery"):
        return False
    allowed = os.getenv("LAB_DELIVERY_UIDS")
    return allowed is None or str(uid) in allowed.split(",")


def init():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE IF NOT EXISTS settings_lab(mode TEXT PRIMARY KEY)")
        mode = "demo" if DEMO else "team"
        row = c.execute("SELECT mode FROM settings_lab").fetchone()
        if row and row[0] != mode:
            raise ValueError("拒绝混用演示库与正式库")
        c.execute("INSERT OR IGNORE INTO settings_lab VALUES(?)", (mode,))
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
         id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, admin INTEGER NOT NULL DEFAULT 0,
         password TEXT, active INTEGER DEFAULT 1, wecom TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS tokens(
         digest TEXT PRIMARY KEY, uid INTEGER REFERENCES users, purpose TEXT NOT NULL, expires INTEGER);
        CREATE TABLE IF NOT EXISTS prefs(uid INTEGER PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS switches(code TEXT PRIMARY KEY, enabled INTEGER);
        CREATE TABLE IF NOT EXISTS health(code TEXT PRIMARY KEY, attempted TEXT, success TEXT, count INTEGER, error TEXT);
        CREATE TABLE IF NOT EXISTS docs(id INTEGER PRIMARY KEY, canonical TEXT NOT NULL UNIQUE);
        CREATE TABLE IF NOT EXISTS evidence(
         doc INTEGER REFERENCES docs, owner INTEGER, source TEXT, payload TEXT, created TEXT,
         PRIMARY KEY(doc,owner,source));
        CREATE INDEX IF NOT EXISTS ev_scope ON evidence(owner,doc);
        CREATE TABLE IF NOT EXISTS links(clue INTEGER, paper INTEGER, owner INTEGER, PRIMARY KEY(clue,paper,owner));
        CREATE TABLE IF NOT EXISTS activities(
         uid INTEGER REFERENCES users, doc INTEGER REFERENCES docs, kind TEXT, occurred TEXT,
         PRIMARY KEY(uid,doc,kind));
        CREATE TABLE IF NOT EXISTS summaries(owner INTEGER, fingerprint TEXT, result TEXT, PRIMARY KEY(owner,fingerprint));
        CREATE TABLE IF NOT EXISTS deliveries(
         uid INTEGER, period TEXT, kind TEXT, part INTEGER, channel TEXT, ids TEXT, body TEXT,
         state TEXT, updated TEXT, error TEXT, PRIMARY KEY(uid,period,kind,part));
        CREATE TABLE IF NOT EXISTS inbound(event TEXT PRIMARY KEY, created TEXT);
        CREATE TABLE IF NOT EXISTS wx_subs(
          uid INTEGER REFERENCES users, feed TEXT, name TEXT, topic TEXT, active INTEGER DEFAULT 1,
          success TEXT, count INTEGER DEFAULT 0, error TEXT, PRIMARY KEY(uid,feed));
        CREATE TABLE IF NOT EXISTS wx_marks(
          uid INTEGER REFERENCES users, doc INTEGER REFERENCES docs, hide INTEGER,
          PRIMARY KEY(uid,doc));
        CREATE TABLE IF NOT EXISTS wechrss_feeds(
          feed TEXT PRIMARY KEY, book_id TEXT UNIQUE, name TEXT);
        CREATE TABLE IF NOT EXISTS wechrss_links(
          digest TEXT PRIMARY KEY, feed TEXT REFERENCES wechrss_feeds);
        CREATE TABLE IF NOT EXISTS wechrss_cache(
          uid INTEGER REFERENCES users, feed TEXT REFERENCES wechrss_feeds,
          checked INTEGER DEFAULT 0, items TEXT, PRIMARY KEY(uid, feed));
        CREATE TABLE IF NOT EXISTS wechrss_urls(
          review_id TEXT PRIMARY KEY, url TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS wechrss_pending(
          uid INTEGER REFERENCES users, link TEXT, topic TEXT, PRIMARY KEY(uid, link));
        CREATE TABLE IF NOT EXISTS wecom_config(
          id INTEGER PRIMARY KEY CHECK(id=1), identity TEXT, room TEXT);
        INSERT OR IGNORE INTO wecom_config(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS wecom_cards(
          task TEXT PRIMARY KEY, doc INTEGER REFERENCES docs, uid INTEGER, target TEXT, expires INTEGER);
        CREATE TABLE IF NOT EXISTS wecom_clicks(
          task TEXT REFERENCES wecom_cards ON DELETE CASCADE, uid INTEGER REFERENCES users,
          PRIMARY KEY(task,uid));
        CREATE TABLE IF NOT EXISTS editions(
         uid INTEGER, period TEXT, kind TEXT, scheduled TEXT, created TEXT,
         mode TEXT, entries TEXT, problems TEXT, PRIMARY KEY(uid,period,kind));
        CREATE TABLE IF NOT EXISTS doc_images(
         doc INTEGER PRIMARY KEY REFERENCES docs, image TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS push_memory(
         id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, doc INTEGER,
         period TEXT NOT NULL, theme TEXT NOT NULL, gist TEXT NOT NULL DEFAULT '',
         ref TEXT NOT NULL DEFAULT '', created TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_push_memory_uid_period ON push_memory(uid, period DESC);
        CREATE TABLE IF NOT EXISTS curations(
         uid INTEGER NOT NULL, period TEXT NOT NULL, fingerprint TEXT NOT NULL,
         picked TEXT NOT NULL, dedupe_note TEXT NOT NULL DEFAULT '',
         rejected_notes TEXT NOT NULL DEFAULT '[]', created TEXT NOT NULL,
         roaming_notes TEXT NOT NULL DEFAULT '[]',
         PRIMARY KEY(uid, period));
        CREATE TABLE IF NOT EXISTS edition_notes(
         uid INTEGER NOT NULL, period TEXT NOT NULL, kind TEXT NOT NULL,
         dedupe_note TEXT NOT NULL DEFAULT '', rejected_notes TEXT NOT NULL DEFAULT '[]',
         roaming_notes TEXT NOT NULL DEFAULT '[]',
         PRIMARY KEY(uid, period, kind));
        """)
        for tbl in ("curations", "edition_notes"):
            cols = {r[1] for r in c.execute(f"PRAGMA table_info({tbl})")}
            if "roaming_notes" not in cols:
                c.execute(f"ALTER TABLE {tbl} ADD COLUMN roaming_notes TEXT NOT NULL DEFAULT '[]'")
        for code in [*SOURCES, *FEATURES]:
            c.execute(
                "INSERT OR IGNORE INTO switches VALUES(?,?)",
                (code, int(code not in ("delivery", "bot", "summary"))),
            )
        if DEMO and not c.execute("SELECT 1 FROM users").fetchone():
            for n, name in enumerate(("海洋", "林溪"), 1):
                c.execute("INSERT INTO users(id,name,admin) VALUES(?,?,?)", (n, name, int(n == 1)))
            for uid in (0, 1, 2):
                p = default_rules()
                if uid == 1:
                    p["topics"]["paper"].update(
                        any=["机器学习势", "分子动力学", "第一性原理", "声子", "interatomic", "DFT"],
                        exclude=["protein"],
                    )
                if uid == 2:
                    p["topics"]["paper"]["any"] = ["battery", "electrolyte", "固态电池", "lithium"]
                    p["topics"]["ai"]["enabled"] = False
                if uid == 0:
                    p["topics"]["paper"]["any"] = ["review", "综述"]
                    for t in TOPICS:
                        p["topics"][t]["limit"] = 2
                save_rules(c, uid, p)
            for item in json.loads((ROOT / "examples" / "reading.json").read_text("utf-8")):
                put(c, item, 0, "sample")


def clean(item):
    obj = {
        k: str(item.get(k) or "").strip()[:n]
        for k, n in dict(
            title=700,
            authors=900,
            journal=250,
            source=150,
            excerpt=8000,
            date=16,
            published=40,
            doi=300,
            evidence=30,
            summary=3000,
        ).items()
    }
    obj["url"] = url(item.get("url", ""))[:3000]
    img = url(item.get("image", ""))[:1000]
    if img.startswith("http://"):
        img = "https://" + img[7:]
    if img.startswith("https://"):
        obj["image"] = img
    if item.get("index_url"):
        obj["index_url"] = url(item["index_url"])[:3000]
    if (
        obj["excerpt"].endswith(obj["title"])
        and obj["evidence"] == "订阅描述"
        and ("Published online:" in obj["excerpt"] or obj["title"] == obj["excerpt"])
    ):
        obj.update(excerpt="", evidence="仅题录")
    obj["topic"] = item.get("topic") or item["type"]
    obj["type"] = item["type"]
    if not obj["title"] or obj["topic"] not in TOPICS or obj["type"] not in (*TOPICS, "clue"):
        raise ValueError("条目标题或类型无效")
    if obj["doi"]:
        parsed = dois(obj["doi"])
        if len(parsed) != 1 or parsed[0] != obj["doi"].lower() or obj["type"] != "paper":
            raise ValueError("DOI 格式不正确")
        obj["doi"] = parsed[0]
    obj["tags"] = tags({**obj, "tags": [str(t)[:50] for t in item.get("tags", [])[:25]]})
    obj["candidates"] = item.get("candidates", [])[:15]
    obj["preprint"] = bool(item.get("preprint") or "arxiv.org/" in obj["url"])
    if not obj["evidence"]:
        obj["evidence"] = "导入摘录" if obj["excerpt"] else "仅题录"
    return obj


def put(c, item, owner, code):
    obj = clean(item)
    canonical = key(obj)
    c.execute("INSERT OR IGNORE INTO docs(canonical) VALUES(?)", (canonical,))
    doc = c.execute("SELECT id FROM docs WHERE canonical=?", (canonical,)).fetchone()[0]
    c.execute(
        """INSERT INTO evidence VALUES(?,?,?,?,?) ON CONFLICT(doc,owner,source)
                 DO UPDATE SET payload=excluded.payload WHERE payload!=excluded.payload""",
        (doc, owner, code, pack(obj), stamp()),
    )
    return doc


def fingerprint(obj, model_name=None):
    tag = model_name if model_name is not None else os.getenv("LAB_MODEL", "")
    return sha(pack([obj["title"], obj["excerpt"], obj["evidence"], tag, "v3"]))


def visible(c, uid, only=None):
    import llm
    import wxfeeds

    subscriptions = {
        "wx:" + r[0]: (r[1], r[2])
        for r in c.execute("SELECT feed,active,topic FROM wx_subs WHERE uid=?", (uid,))
    }
    marks = dict(c.execute("SELECT doc,hide FROM wx_marks WHERE uid=?", (uid,)))
    sql = """SELECT doc,owner,source,payload,created FROM evidence WHERE owner IN (0,?)"""
    pars = [uid]
    if only is not None:
        sql += " AND doc=?"
        pars.append(only)
    switches = modules(c)
    user_llm = llm.load_config(uid) if uid else None
    memo = {}
    if switches["summary"]:
        memo = {
            (r[0], r[1]): r[2] for r in c.execute("SELECT * FROM summaries WHERE owner IN (0,?)", (uid,))
        }
    elif uid and user_llm:
        memo = {
            (r[0], r[1]): r[2] for r in c.execute("SELECT * FROM summaries WHERE owner=?", (uid,))
        }
    records = {}
    for r in c.execute(sql, pars):
        obj = json.loads(r["payload"])
        if r["source"] in subscriptions:
            obj["topic"] = subscriptions[r["source"]][1]
        if not switches.get(obj["topic"]):
            continue
        records.setdefault(r["doc"], []).append((r, obj))
    acts = {}
    for r in c.execute("SELECT * FROM activities WHERE uid=?", (uid,)):
        acts.setdefault(r["doc"], {})[r["kind"]] = r["occurred"]
    links = {}
    for clue, paper, owner in c.execute("SELECT * FROM links WHERE owner IN (0,?)", (uid,)):
        if clue in records and paper in records:
            links.setdefault(clue, []).append(paper)
            links.setdefault(paper, []).append(clue)
    images = dict(c.execute("SELECT doc,image FROM doc_images"))
    out = {}
    for doc, items in records.items():
        followed = [(r, o) for r, o in items if subscriptions.get(r["source"], (False,))[0]]
        current = [(r, o) for r, o in items if r["source"] not in subscriptions]
        if not followed and not current and not acts.get(doc):
            continue
        items = followed + current or items
        r, obj = max(
            followed or items,
            key=lambda it: (
                bool(it[1]["summary"]),
                it[1]["evidence"] == "论文摘要",
                len(it[1]["excerpt"]),
                it[0]["owner"] == 0,
            ),
        )
        if wxfeeds.is_feed(r["source"]):
            obj["wx"] = True
            obj["followed"] = bool(followed)
            obj["wxFeed"] = r["source"].removeprefix("wx:")
            reason = wxfeeds.ad_reason(obj["title"])
            obj["blocked"] = ("手动标记" if marks[doc] else "") if doc in marks else reason
            if not current and not followed:
                obj["archivedFeed"] = True
        obj.update(
            id=doc,
            code=f"R{doc:04d}",
            created=min(i[0]["created"] for i in items),
            sources=list(dict.fromkeys(i[1]["source"] for i in items)),
            origins=[
                {"name": name, "url": link, "private": private}
                for name, link, private in dict.fromkeys(
                    (i[1]["source"], i[1]["url"], bool(i[0]["owner"])) for i in items
                )
            ],
            private=bool(r["owner"]),
            has_private=any(i[0]["owner"] for i in items),
            activity=acts.get(doc, {}),
            links=sorted(set(links.get(doc, []))),
            image=obj.get("image") or images.get(doc) or "",
        )
        if DEMO and not obj["private"] and obj["doi"] in NOTES:
            note = NOTES[obj["doi"]]
            obj["headline"] = note["headline"]
            if obj["evidence"] == "论文摘要" and "summary" in note:
                obj.update(summary=note["summary"], evidence="论文摘要解读")
        generated = None
        if uid and user_llm:
            generated = memo.get((uid, fingerprint(obj, user_llm["model"])))
        if not generated:
            generated = memo.get((r["owner"], fingerprint(obj)))
        if generated:
            if generated.startswith("{"):
                try:
                    parsed = json.loads(generated)
                    if isinstance(parsed, dict) and parsed.get("summary"):
                        obj["summary"] = str(parsed["summary"])
                        if parsed.get("headline"):
                            obj["headline"] = str(parsed["headline"])
                        obj["generated"] = True
                    else:
                        obj["summary"] = generated
                        obj["generated"] = True
                except ValueError:
                    obj["summary"] = generated
                    obj["generated"] = True
            else:
                obj["summary"] = generated
                obj["generated"] = True
        out[doc] = obj
    return out


def require_doc(c, uid, doc):
    result = visible(c, uid, doc).get(doc)
    if result is None:
        raise ValueError("内容不存在或不可见")
    return result


def activity(c, uid, doc, kind):
    if kind not in ("save", "unsave", "share"):
        raise ValueError("操作无效")
    if kind in ("save", "unsave") and not enabled(c, "favorites"):
        raise ValueError("收藏已停用")
    require_doc(c, uid, doc)
    if kind == "unsave":
        c.execute("DELETE FROM activities WHERE uid=? AND doc=? AND kind='save'", (uid, doc))
        return
    if (
        kind == "share"
        and not c.execute("SELECT 1 FROM evidence WHERE owner=0 AND doc=?", (doc,)).fetchone()
    ):
        raise ValueError("私有条目请先通过分享确认页公开")
    c.execute("INSERT OR IGNORE INTO activities VALUES(?,?,?,?)", (uid, doc, kind, stamp()))


def share(c, uid, doc):
    obj = require_doc(c, uid, doc)
    if not c.execute("SELECT 1 FROM evidence WHERE owner=0 AND doc=?", (doc,)).fetchone():
        # Publish the confirmed bibliographic fields only. Never copy a private excerpt.
        data = {
            k: obj[k]
            for k in ("type", "topic", "title", "url", "doi", "authors", "journal", "date", "preprint")
        }
        data["source"] = "组内分享"
        put(c, data, 0, "shared")
    activity(c, uid, doc, "share")


def temp_token(c, uid, purpose, seconds):
    token = secrets.token_urlsafe(24)
    c.execute(
        "DELETE FROM tokens WHERE expires<=? OR (uid=? AND purpose=? AND purpose!='session')",
        (int(now().timestamp()), uid, purpose),
    )
    c.execute(
        "INSERT INTO tokens VALUES(?,?,?,?)",
        (sha(token), uid, purpose, int(now().timestamp()) + seconds),
    )
    return token


def consume(c, token, purpose):
    row = c.execute(
        "DELETE FROM tokens WHERE digest=? AND purpose=? AND expires>? RETURNING uid",
        (sha(token), purpose, int(now().timestamp())),
    ).fetchone()
    if not row:
        raise ValueError("凭证已使用或过期")
    return row[0]
