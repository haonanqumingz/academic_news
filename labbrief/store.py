"""SQLite ownership boundary. Every view is derived from visible source rows."""

import datetime as dt
import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from labris import DOI, dois, key, url
from labbrief.feeds.sources import CN, SOURCES, TOPIC_NAMES, TOPIC_TERM_LIMIT, tags, topic_terms

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.getenv("LAB_HOME", ROOT / "runtime")).resolve()
_MODE = os.getenv("LAB_MODE", "demo")
if _MODE not in ("demo", "team", "personal"):
    raise RuntimeError("LAB_MODE 应为 demo、team 或 personal")
DEMO = _MODE == "demo"
PERSONAL = _MODE == "personal"
DB = DATA / f"{_MODE}.sqlite3"
TOPICS = {"paper": "专业论文", "ai": "AI 新闻"}
FEATURES = ["ris", "manual", "favorites", "weekly", "summary", "delivery", "bot"] + list(TOPICS)
GROUP = 0
NOTES = json.loads((ROOT / "examples" / "notes.json").read_text("utf-8")) if DEMO else {}


def mode():
    return "personal" if PERSONAL else "demo" if DEMO else "team"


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
GENERAL_PROFILE = "根据论文的研究问题、证据质量、方法与局限筛选。没有明确的研究方向时，不假设读者的学科或研究对象。"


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
            t: dict(enabled=True, any=[], must=[], exclude=[], sources=[], limit=5, preprints=False, clues=False)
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
    # A pre-rotation bilingual profile disclosed at most 18 interests. Keep
    # the remainder local on upgrade and on restore, until the user opts in.
    if (PERSONAL and not merged.pop("_rotate_terms", False)
            and merged.get("search_mode") == "bilingual" and not merged.get("query_terms")):
        words = topic_terms(merged["topics"]["paper"]["any"], limit=TOPIC_TERM_LIMIT + 1)
        if len(words) > TOPIC_TERM_LIMIT:
            merged["query_terms"] = words[:TOPIC_TERM_LIMIT]
    return merged


def save_rules(c, uid, value):
    if PERSONAL and value.get("search_mode") == "bilingual" and not value.get("query_terms"):
        value = dict(value, _rotate_terms=True)
    c.execute("INSERT OR REPLACE INTO prefs VALUES(?,?)", (uid, pack(value)))
    if PERSONAL:
        # Here the one user's AI preference also controls background collection.
        c.execute("UPDATE switches SET enabled=? WHERE code='ai'", (value["topics"]["ai"]["enabled"],))


def modules(c):
    return {r[0]: bool(r[1]) for r in c.execute("SELECT code,enabled FROM switches")}


def enabled(c, code):
    row = c.execute("SELECT enabled FROM switches WHERE code=?", (code,)).fetchone()
    return bool(row and row[0])


def source_catalog(c):
    """Personal sources belong to a single database, never the process-wide defaults."""
    if not PERSONAL:
        return SOURCES
    if enabled(c, "topic_search"):
        catalog = {
            code: (TOPIC_NAMES.get(code, name), topic, url, kind)
            for code, (name, topic, url, kind) in SOURCES.items()
            if code in TOPIC_NAMES or (topic == "ai" and kind != "wechat")
        }
    else:
        catalog = SOURCES.copy()
        if rules(c, 1).get("search_mode", "default") != "default":
            for code, label in TOPIC_NAMES.items():
                catalog[code] = (label, *catalog[code][1:])
    for issn, name in c.execute("SELECT issn,name FROM journal_subscriptions ORDER BY name"):
        catalog["journal-" + issn] = (name, "paper", issn, "journal")
    return catalog


def search_phrases(c):
    """None preserves legacy public queries. [] intentionally skips topic searches."""
    from labbrief.feeds.topic_plan import phrases

    pref = rules(c, 1)
    mode = pref.get("search_mode", "default")
    if mode == "default" and not enabled(c, "topic_search"):
        return None
    words = (pref.get("query_terms") if mode != "default" else None) or pref["topics"]["paper"]["any"]
    return phrases(words, bilingual=mode == "bilingual")


def collection_sources(c):
    active = modules(c)
    terms = search_phrases(c) if PERSONAL else None
    paper = rules(c, 1)["topics"]["paper"] if terms is not None else None
    selected = {}
    for code, source in source_catalog(c).items():
        if not active.get(code) or not active.get(source[1]):
            continue
        if paper is not None and source[1] == "paper":
            if not paper["enabled"]:
                continue
            if code in TOPIC_NAMES and (not terms or (code == "arxiv" and not paper["preprints"])):
                continue
        selected[code] = source
    return selected


def can_deliver(c, uid):
    if mode() != "team" or os.getenv("LAB_SEND") != "1" or not enabled(c, "delivery"):
        return False
    allowed = os.getenv("LAB_DELIVERY_UIDS")
    return allowed is None or str(uid) in allowed.split(",")


def trial():
    return PERSONAL and os.getenv("LAB_TRIAL") == "1"


def init_switches(c):
    by_topic = PERSONAL and enabled(c, "topic_search")
    for code in [*SOURCES, *FEATURES]:
        initial = code not in ("delivery", "bot", "summary")
        if by_topic and code in SOURCES:
            initial = code in TOPIC_NAMES or (
                SOURCES[code][1] == "ai" and SOURCES[code][3] != "wechat"
            )
        c.execute(
            "INSERT OR IGNORE INTO switches VALUES(?,?)",
            (code, int(initial)),
        )


def fresh_rules(c):
    p = default_rules()
    p["search_mode"] = "bilingual"
    p["smart_curate"] = False
    p["topics"]["paper"].update(preprints=True, clues=False)
    p["topics"]["ai"]["enabled"] = False
    save_rules(c, 1, p)


def init():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE IF NOT EXISTS settings_lab(mode TEXT PRIMARY KEY)")
        row = c.execute("SELECT mode FROM settings_lab").fetchone()
        if row and row[0] != mode():
            raise ValueError("不同运行模式不能混用数据库")
        c.execute("INSERT OR IGNORE INTO settings_lab VALUES(?)", (mode(),))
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
        # Only a new personal library opts into keyword-driven sources. Do not
        # transmit an existing user's locally saved filters on upgrade.
        fresh = PERSONAL and not c.execute("SELECT 1 FROM users").fetchone()
        if fresh:
            c.execute("INSERT OR REPLACE INTO switches VALUES('topic_search',1)")
        init_switches(c)
        if PERSONAL:
            from labbrief.feeds import github_digest

            github_digest.init(c)
            c.execute("""CREATE TABLE IF NOT EXISTS wx_post_votes(
                doc INTEGER PRIMARY KEY REFERENCES docs(id) ON DELETE CASCADE,
                vote INTEGER NOT NULL CHECK(vote IN (-1,1)), updated TEXT NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS journal_subscriptions(
                issn TEXT PRIMARY KEY, name TEXT NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS personal_wx_rss(
                feed TEXT PRIMARY KEY, url TEXT NOT NULL UNIQUE, biz TEXT NOT NULL)""")
            c.executemany("INSERT OR IGNORE INTO switches(code,enabled) VALUES(?,1)",
                          [("adaptive",), ("semantic",), ("explore",)])
            c.execute("""CREATE TABLE IF NOT EXISTS research_projects(
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, terms TEXT NOT NULL)""")
            if not any(r[1] == "weight" for r in c.execute("PRAGMA table_info(research_projects)")):
                c.execute("""ALTER TABLE research_projects ADD COLUMN weight
                          INTEGER NOT NULL DEFAULT 1 CHECK(weight BETWEEN 1 AND 10)""")
            # An explicit NULL means "keep ungrouped". No row means auto-classify.
            c.execute("""CREATE TABLE IF NOT EXISTS paper_projects(
                doc INTEGER PRIMARY KEY REFERENCES docs(id) ON DELETE CASCADE,
                project INTEGER REFERENCES research_projects(id) ON DELETE CASCADE)""")
            c.execute("CREATE TABLE IF NOT EXISTS reading_folder(path TEXT PRIMARY KEY)")
            c.execute("""CREATE TABLE IF NOT EXISTS paper_ratings(
                doc INTEGER PRIMARY KEY REFERENCES docs(id) ON DELETE CASCADE,
                stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5), updated TEXT NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS zotero_profile(
                uid INTEGER PRIMARY KEY CHECK(uid=1), enabled INTEGER NOT NULL, profile TEXT NOT NULL)""")
            c.execute("CREATE TABLE IF NOT EXISTS ablesci_checkins(day TEXT PRIMARY KEY)")
            c.execute("""CREATE TABLE IF NOT EXISTS mobile_push_history(
                id INTEGER PRIMARY KEY, date TEXT NOT NULL, daily INTEGER, state TEXT NOT NULL,
                UNIQUE(date,daily))""")
            c.execute("""CREATE TABLE IF NOT EXISTS mobile_outbox(
                date TEXT PRIMARY KEY, authorization TEXT NOT NULL, due TEXT NOT NULL,
                failures INTEGER NOT NULL DEFAULT 0, cache TEXT, detail TEXT NOT NULL DEFAULT '')""")
            c.execute("""CREATE TABLE IF NOT EXISTS daily_guides(
                period TEXT NOT NULL, doc INTEGER NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
                source TEXT NOT NULL, note TEXT NOT NULL, PRIMARY KEY(period,doc))""")
            c.execute("""CREATE TABLE IF NOT EXISTS library_guides(
                doc INTEGER PRIMARY KEY REFERENCES docs(id) ON DELETE CASCADE,
                source TEXT NOT NULL, note TEXT NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS library_auto(
                id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL,
                last_doc INTEGER NOT NULL, revision INTEGER NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS library_jobs(
                content TEXT PRIMARY KEY, doc INTEGER NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
                state TEXT NOT NULL)""")
            # Paid requests surviving a user-initiated restore cannot rely on old document IDs.
            c.execute("CREATE TABLE IF NOT EXISTS guide_history(content TEXT PRIMARY KEY, note TEXT)")
            c.execute("""CREATE TABLE IF NOT EXISTS ablesci_requests(
                doc INTEGER PRIMARY KEY REFERENCES docs(id) ON DELETE CASCADE,
                state TEXT NOT NULL, updated TEXT NOT NULL)""")
        if fresh:
            c.execute("INSERT INTO users(id,name,admin) VALUES(1,'我',1)")
            fresh_rules(c)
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


def learning_state(c):
    row = c.execute("SELECT enabled,profile FROM zotero_profile WHERE uid=1").fetchone() if PERSONAL else None
    if row:
        return {"enabled": bool(row["enabled"]), "active": json.loads(row["profile"])}
    return {"enabled": False, "active": None}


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
    if item.get("abstract_source") == "OpenAlex":
        obj["abstract_source"] = "OpenAlex"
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
    if PERSONAL and not owner and reading_paper(obj):
        if code in ("openalex", "arxiv"):
            from labbrief.feeds.sources import topic_terms

            hits = topic_terms(item.get("searchHits"))
            if hits:
                obj["searchHits"] = hits
        if code == "openalex-related":
            previous = c.execute("SELECT payload FROM evidence WHERE doc=? AND owner=0 AND source=?",
                                 (doc, code)).fetchone()
            links = json.loads(previous[0]).get("related", []) if previous else []
            for link in item.get("related", ()):
                if (isinstance(link, dict) and link.get("kind") in ("similar", "citation")
                        and isinstance(link.get("doi"), str) and DOI.fullmatch(link["doi"])):
                    value = {"kind": link["kind"], "doi": link["doi"].lower()}
                    if value not in links:
                        links.append(value)
            obj["related"] = links
    # A transient metadata-only response must not discard a verified public abstract.
    if (PERSONAL and owner == 0 and (code == "openalex-related" or code.startswith("journal-") or
            (code in SOURCES and SOURCES[code][3] != "wechat"))
            and obj.get("doi") and obj["type"] == "paper"
            and (not obj.get("excerpt") or obj.get("evidence") in ("仅题录", "订阅描述"))):
        previous = c.execute("SELECT payload FROM evidence WHERE doc=? AND owner=0 AND source=?",
                             (doc, code)).fetchone()
        if previous:
            old = json.loads(previous[0])
            if (old.get("doi") == obj["doi"] and old.get("title") == obj["title"]
                    and old.get("evidence") == "论文摘要" and old.get("excerpt") and not old.get("generated")):
                obj.update(excerpt=old["excerpt"], evidence="论文摘要")
                if old.get("abstract_source"):
                    obj["abstract_source"] = old["abstract_source"]
                obj["tags"] = tags(obj)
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
    from labbrief import llm
    from labbrief.feeds import wxfeeds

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
    acts, ratings = {}, {}
    personal = PERSONAL and uid == 1
    votes = dict(c.execute("SELECT doc,vote FROM wx_post_votes")) if personal else {}
    act_sql = "SELECT * FROM activities WHERE uid=?"
    if personal:
        act_sql = """SELECT a.*,r.stars,r.updated FROM activities a
            LEFT JOIN paper_ratings r ON a.kind='read' AND a.doc=r.doc WHERE a.uid=?"""
    for r in c.execute(act_sql, (uid,)):
        activity = acts.setdefault(r["doc"], {})
        activity[r["kind"]] = r["occurred"]
        if personal and r["stars"]:
            activity["rated"] = r["updated"]
            ratings[r["doc"]] = r["stars"]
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
            if personal:
                obj["wxVote"] = votes.get(doc, 0)
            obj["followed"] = bool(followed)
            obj["wxFeed"] = r["source"].removeprefix("wx:")
            reason = wxfeeds.ad_reason(obj["title"])
            obj["blocked"] = ("手动标记" if marks[doc] else "") if doc in marks else reason
            if not current and not followed:
                obj["archivedFeed"] = True
        if personal:
            obj["rating"] = ratings.get(doc, 0)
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
        if personal and reading_paper(obj):
            from labbrief.recommendations import discovery

            discovery.annotate(obj, items)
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


def reading_paper(obj):
    return obj.get("type") == obj.get("topic") == "paper" and not obj.get("wx")


def _paper_for_update(c, uid, doc):
    if not PERSONAL or uid != 1:
        raise ValueError("操作无效")
    # Serialize rating changes with dismissal and changes of reading state.
    if not c.in_transaction:
        c.execute("BEGIN IMMEDIATE")
    obj = require_doc(c, uid, doc)
    if not reading_paper(obj):
        raise ValueError("仅论文可标记阅读状态。")
    return obj


def rate_paper(c, uid, doc, rating):
    if type(rating) is not int or not 0 <= rating <= 5:
        raise ValueError("请评 1 至 5 星，或选 0 清除评价。")
    obj = _paper_for_update(c, uid, doc)
    if obj["activity"].get("dismiss"):
        raise ValueError("请先恢复兴趣，再评价这篇论文。")
    if not obj["activity"].get("read"):
        raise ValueError("请先将这篇论文标为已读。")
    if rating == obj["rating"]:
        return
    if rating:
        c.execute(
            """INSERT INTO paper_ratings(doc,stars,updated) VALUES(?,?,?)
            ON CONFLICT(doc) DO UPDATE SET stars=excluded.stars, updated=excluded.updated""",
            (doc, rating, now().isoformat(timespec="microseconds")),
        )
    else:
        c.execute("DELETE FROM paper_ratings WHERE doc=?", (doc,))


def mark_reading(c, uid, doc, action, *, clear_rating=None):
    if action not in ("want", "read", "unmark", "dismiss", "restore"):
        raise ValueError("操作无效")
    obj = _paper_for_update(c, uid, doc)
    if action == "restore":
        c.execute("DELETE FROM activities WHERE uid=? AND doc=? AND kind='dismiss'", (uid, doc))
        return
    if action == "dismiss":
        # Dismissal revokes download permission, but keeps reading history.
        c.execute("DELETE FROM activities WHERE uid=? AND doc=? AND kind='want'", (uid, doc))
        c.execute("INSERT OR IGNORE INTO activities VALUES(?,?,?,?)",
                  (uid, doc, action, now().isoformat(timespec="microseconds")))
        return
    if obj["activity"].get("dismiss"):
        raise ValueError("请先恢复兴趣，再修改阅读状态。")
    if action != "read" and obj["rating"]:
        if clear_rating != obj["rating"]:
            raise ValueError("这篇论文有阅读评价，请核对并确认清除后再修改状态。")
        c.execute("DELETE FROM paper_ratings WHERE doc=?", (doc,))
    # Keep the original timestamp on repeated clicks. A fresh 'want' also
    # identifies the period in which a one-use download was authorized.
    c.execute(
        "DELETE FROM activities WHERE uid=? AND doc=? AND kind IN ('want','read') AND kind<>?",
        (uid, doc, action),
    )
    if action != "unmark":
        c.execute("INSERT OR IGNORE INTO activities VALUES(?,?,?,?)",
                  (uid, doc, action, now().isoformat(timespec="microseconds")))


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
