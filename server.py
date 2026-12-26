"""Lab Brief web application. See README.md for demo and team startup."""

import asyncio
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from threading import Lock
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

import editions
import editor
import interaction
import labris
import llm
import store as s
import websearch
import wechrss
import wecom
import wxfeeds
from sources import SOURCES, resolve

COOKIE = "lab_demo" if s.DEMO else "lab_team"


@asynccontextmanager
async def lifespan(app):
    s.init()
    tasks = []
    if os.getenv("LAB_JOBS") == "1":
        from delivery import worker

        tasks.append(asyncio.create_task(worker()))
    if not s.DEMO and os.getenv("LAB_BOT") == "1":
        from wecom import listen

        tasks.append(asyncio.create_task(listen()))
    yield
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/assets", StaticFiles(directory=s.ROOT / "static"), name="assets")


@app.middleware("http")
async def access(req: Request, call_next):
    host = req.headers.get("host", "").lower().split(":")[0]
    if host not in ("127.0.0.1", "localhost", os.getenv("LAB_HOSTNAME", "localhost").lower()) or (
        s.DEMO
        and (host not in ("127.0.0.1", "localhost") or req.client.host not in ("127.0.0.1", "::1"))
    ):
        return Response(status_code=403)
    if req.method not in ("GET", "HEAD"):
        if req.headers.get("x-lab") != "1" or req.headers.get("sec-fetch-site", "same-origin") not in (
            "same-origin",
            "none",
        ):
            return Response(status_code=403)
        if req.headers.get("origin") and urlsplit(req.headers["origin"]).netloc != req.headers["host"]:
            return Response(status_code=403)
        if int(req.headers.get("content-length", "0")) > 4_000_000:
            return Response(status_code=413)
    resp = await call_next(req)
    resp.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data: https:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; style-src 'self' 'unsafe-inline'",
        }
    )
    return resp


@app.exception_handler(ValueError)
async def invalid(req, err):
    return JSONResponse({"detail": str(err)[:200]}, 400)


@app.get("/")
def home():
    return FileResponse(s.ROOT / "static" / "index.html")


def user(request: Request):
    with s.db() as c:
        u = c.execute(
            """SELECT u.id,u.name,u.admin,u.wecom IS NOT NULL bound FROM users u JOIN tokens t ON t.uid=u.id
          WHERE u.active AND t.purpose='session' AND t.expires>? AND t.digest=?""",
            (time.time(), s.sha(request.cookies.get(COOKIE, ""))),
        ).fetchone()
        if not u:
            raise HTTPException(401, "请登录")
        return dict(u)


def admin(u=Depends(user)):
    if not u["admin"]:
        raise HTTPException(403, "仅限管理员")
    return u


def audience(u, group):
    if group and not u["admin"]:
        raise HTTPException(403, "群规则仅管理员可修改")
    return 0 if group else u["id"]


def password(value, salt):
    return hashlib.scrypt(value.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()


def invite(c, name, is_admin=False):
    if not name.strip() or len(name) > 40:
        raise ValueError("请输入 1–40 字的成员名")
    try:
        uid = c.execute(
            "INSERT INTO users(name,admin) VALUES(?,?)", (name.strip(), int(is_admin))
        ).lastrowid
    except sqlite3.IntegrityError as e:
        raise ValueError("该名称已被使用") from e
    return s.temp_token(c, uid, "invite", 86400)


class Form(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Login(Form):
    name: str = Field(default="", max_length=40)
    password: str = Field(default="", max_length=200)
    invite: str = Field(default="", max_length=100)
    demo: int = 0


attempts = defaultdict(deque)
gate = Lock()


@app.get("/api/mode")
def mode():
    return {
        "demo": s.DEMO,
        "preview": os.getenv("LAB_TEAM_PREVIEW") == "1",
        "jobs": os.getenv("LAB_JOBS") == "1",
    }


@app.post("/api/login")
def login(form: Login, request: Request, response: Response):
    with s.db() as c:
        if s.DEMO:
            uid = form.demo
            if uid not in (1, 2):
                raise HTTPException(401, "请选择演示身份")
        else:
            with gate:
                q = attempts[request.client.host]
                while q and q[0] < time.time() - 60:
                    q.popleft()
                if len(q) >= 12:
                    raise HTTPException(429, "请稍后再试")
                q.append(time.time())
            if form.invite:
                if len(form.password) < 10:
                    raise ValueError("请设置至少 10 位口令")
                uid = s.consume(c, form.invite, "invite")
                salt = secrets.token_hex(16)
                if not c.execute(
                    "UPDATE users SET password=? WHERE id=? AND active AND password IS NULL",
                    (salt + ":" + password(form.password, salt), uid),
                ).rowcount:
                    raise ValueError("邀请无效")
            else:
                row = c.execute(
                    "SELECT * FROM users WHERE name=? AND active AND password IS NOT NULL", (form.name,)
                ).fetchone()
                salt, secret = row["password"].split(":") if row else ("fake", "")
                if not hmac.compare_digest(password(form.password, salt), secret):
                    raise HTTPException(401, "账号或口令错误")
                uid = row["id"]
            with gate:
                q.clear()
        c.execute(
            "DELETE FROM tokens WHERE digest=? AND purpose='session'",
            (s.sha(request.cookies.get(COOKIE, "")),),
        )
        token = s.temp_token(c, uid, "session", 86400 * 7)
    response.set_cookie(
        COOKIE,
        token,
        max_age=86400 * 7,
        httponly=True,
        samesite="strict",
        secure=os.getenv("LAB_HTTPS") == "1",
    )
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    with s.db() as c:
        c.execute("DELETE FROM tokens WHERE digest=?", (s.sha(request.cookies.get(COOKIE, "")),))
    response.delete_cookie(COOKIE)
    return {"ok": True}


class Topic(Form):
    enabled: bool
    any: list[str]
    must: list[str]
    exclude: list[str]
    sources: list[str]
    limit: int = Field(ge=1, le=30)
    preprints: bool = False
    clues: bool = False

    @field_validator("any", "must", "exclude", "sources")
    @classmethod
    def words(cls, v):
        if len(v) > 80 or any(len(w) > 160 for w in v):
            raise ValueError("关键词过多或过长")
        return list(dict.fromkeys(filter(None, v)))


class Rules(Form):
    topics: dict[str, Topic]
    daily: bool
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    weekly: bool
    week_ai: bool = False
    week_day: int = Field(ge=0, le=6)
    week_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    skip_group: bool = False
    cards: bool = False
    smart_curate: bool = True
    profile: str = Field(default="", max_length=1200)

    def checked(self):
        if set(self.topics) != set(s.TOPICS):
            raise ValueError("板块不全")
        for t in self.topics.values():
            if set(w.casefold() for w in t.exclude) & set(w.casefold() for w in t.must + t.any):
                raise ValueError("关注词与排除词有冲突")
        return self.model_dump()


@app.get("/api/dashboard")
def dashboard(u=Depends(user)):
    uid = u["id"]
    with s.db() as c:
        docs = s.visible(c, uid)
        active = s.modules(c)
        mine, reasons = editor.selection(c, uid, items=docs)
        shared_docs = s.visible(c, 0)
        group = editor.selection(c, 0, items=shared_docs)[0]
        board = [
            dict(shared_docs[r["doc"]], actions=[r["name"] + " 分享"], occurred=r["occurred"])
            for r in c.execute(
                """SELECT a.doc,u.name,a.occurred FROM activities a JOIN users u ON u.id=a.uid
               WHERE kind='share' ORDER BY occurred DESC"""
            )
            if r["doc"] in shared_docs
        ]
        public = [dict(i) for i in group]
        today = s.now().date().isoformat()
        current = None
        if editions.recorded(c, uid, today, "daily"):
            current = editions.read(c, uid, today, "daily", docs)
        logs = [
            dict(r)
            for r in c.execute(
                """SELECT period,kind,state,channel,updated,error,body FROM deliveries
            WHERE uid=? ORDER BY updated DESC,part LIMIT 50""",
                (uid,),
            )
        ]
        today_docs = [docs[e["id"]] for e in (current or {}).get("entries", []) if e.get("id") in docs]
        checked_imgs = {r[0] for r in c.execute("SELECT doc FROM doc_images")}
        cur = editor.get_curation(c, uid, today)
        user_rules = s.rules(c, uid)
        needs_curate = bool(
            user_rules.get("smart_curate", True) and llm.configured(uid) and not cur
        )
        needs_enrich = needs_curate or any(
            (
                not (i.get("summary") and i.get("headline"))
                and (i.get("excerpt") or i.get("doi") or i.get("wx"))
            )
            or (not i.get("image") and i.get("url") and i["id"] not in checked_imgs)
            for i in [*mine, *today_docs]
        )
        if needs_enrich:
            editor.trigger_enrich_user(uid, extra_ids=[i["id"] for i in today_docs])
        view = {
            "user": u,
            "demo": s.DEMO,
            "time": s.stamp(),
            "items": list(docs.values()),
            "wechat": {
                "catalog": wxfeeds.catalog(),
                "subscriptions": wxfeeds.subscriptions(c, uid),
                "pending": wxfeeds.pending(c, uid) if wechrss.enabled() else [],
                "wechrss": wechrss.status(uid),
            },
            "rules": user_rules,
            "defaultProfile": s.DEFAULT_PROFILE,
            "curation": (
                {
                    "dedupeNote": cur["dedupe_note"],
                    "rejectedNotes": cur["rejected_notes"],
                    "roamingNotes": cur.get("roaming_notes", []),
                    "created": cur["created"],
                }
                if cur
                else None
            ),
            "personal": [{"id": i["id"], "reason": i["reason"]} for i in mine],
            "today": current,
            "rejected": reasons,
            "group": public,
            "board": board,
            "modules": active,
            "sources": [
                {"code": k, "name": v[0], "topic": v[1], "kind": v[3]} for k, v in SOURCES.items()
            ],
            "health": [dict(r) for r in c.execute("SELECT * FROM health")],
            "logs": logs,
            "editions": editions.index(c, uid),
            "groupEditions": editions.index(c, 0),
            "refreshing": editor.lock.locked(),
            "enriching": editor.is_enriching(uid),
            "model": editor.model_ready(uid),
            "llm": llm.public_config(uid),
            "websearch": websearch.public_config(uid),
            "jobs": os.getenv("LAB_JOBS") == "1",
            "wecom": wecom.status(c),
            "outbound": s.can_deliver(c, uid),
            "groupOutbound": s.can_deliver(c, 0),
            "pairedDelivery": os.getenv("LAB_SEND_GROUP") == "1",
            "previewMode": os.getenv("LAB_TEAM_PREVIEW") == "1",
        }
        if u["admin"]:
            view["wecom"]["setup"] = local_setup()
            view["groupLogs"] = [
                dict(r)
                for r in c.execute("""SELECT period,kind,state,channel,updated,error,body
                FROM deliveries WHERE uid=0 ORDER BY updated DESC,part LIMIT 50""")
            ]
            view.update(
                groupRules=s.rules(c, 0),
                members=[
                    dict(r)
                    for r in c.execute(
                        "SELECT id,name,admin,active,password IS NOT NULL registered,wecom IS NOT NULL bound FROM users"
                    )
                ],
            )
        return view


class WechRssLink(Form):
    link: str = Field(max_length=4096)
    topic: str = ""


@app.get("/api/wechrss/status")
def wechrss_state(u=Depends(user)):
    return wechrss.status(u["id"])


@app.post("/api/wechrss/login/start")
def wechrss_login_start(u=Depends(user)):
    return wechrss.start_login(u["id"])


@app.post("/api/wechrss/login/cancel")
def wechrss_login_cancel(u=Depends(user)):
    return wechrss.cancel_login(u["id"])


@app.post("/api/wechrss/logout")
def wechrss_logout(u=Depends(user)):
    return wechrss.logout(u["id"])


@app.post("/api/wechrss/follow")
def wechrss_follow(form: WechRssLink, u=Depends(user)):
    return wechrss.subscribe(u["id"], form.link, form.topic)


@app.post("/api/wechrss/forget")
def wechrss_forget(form: WechRssLink, u=Depends(user)):
    if not wechrss.enabled():
        raise ValueError("请在课题组正式版管理 WechRss 订阅")
    with s.db() as c:
        c.execute(
            "DELETE FROM wechrss_pending WHERE uid=? AND link=?", (u["id"], wechrss.normalize(form.link))
        )
    return {"ok": True}


class FeedAction(Form):
    feed: str = Field(max_length=64)
    topic: str = ""


@app.post("/api/wechat/catalog")
def refresh_catalog(u=Depends(user)):
    return {"count": len(wxfeeds.catalog(update=True))}


@app.post("/api/wechat/mark/{doc}")
def mark_ad(doc: int, hide: bool, u=Depends(user)):
    with s.db() as c:
        if not s.require_doc(c, u["id"], doc).get("wx"):
            raise ValueError("仅可标记公众号文章")
        c.execute("INSERT OR REPLACE INTO wx_marks VALUES(?,?,?)", (u["id"], doc, int(hide)))
    return {"ok": True}


@app.post("/api/wechat/{action}")
def manage_feed(action: str, form: FeedAction, u=Depends(user)):
    return wxfeeds.change(u["id"], form.feed, action, form.topic)


@app.get("/api/edition/{kind}/{period}")
def edition(kind: str, period: str, group: bool = False, u=Depends(user)):
    with s.db() as c:
        return editions.read(c, 0 if group else u["id"], period, kind)


@app.post("/api/rules")
def update_rules(form: Rules, group: bool = False, preview: bool = False, u=Depends(user)):
    uid = audience(u, group)
    prefs = form.checked()
    with s.db() as c:
        if not preview:
            s.save_rules(c, uid, prefs)
            if uid:
                c.execute("DELETE FROM curations WHERE uid=? AND period=?", (uid, s.now().date().isoformat()))
        items, reject = editor.selection(c, uid, prefs)
        return {
            "items": [dict(id=i["id"], title=i["title"], reason=i["reason"]) for i in items],
            "reject": reject,
        }


@app.post("/api/curation/run")
def run_curation(u=Depends(user)):
    uid = u["id"]
    if not llm.configured(uid):
        raise ValueError("请先在「订阅设置 → 个人大模型 API」中配置你自己的模型 API")
    cur = editor.curate_user(uid, force=True)
    if not cur:
        raise ValueError("当前候选池为空或模型未返回有效精筛结果，请检查订阅来源与模型配置")
    editor.enrich_user(uid, limit=15, force_curate=False)
    today = s.now().date().isoformat()
    with s.db() as c:
        docs = s.visible(c, uid)
        items = editor.selection(c, uid, items=docs)[0]
        if editions.recorded(c, uid, today, "daily"):
            rows = []
            for item in items:
                entry = {k: item[k] for k in editions.FIELDS if k in item}
                if not item.get("summary"):
                    entry["excerpt"] = item["excerpt"][:260]
                rows.append(entry)
            c.execute(
                "UPDATE editions SET entries=?, created=? WHERE uid=? AND period=? AND kind='daily'",
                (s.pack(rows), s.stamp(), uid, today),
            )
            c.execute(
                "INSERT OR REPLACE INTO edition_notes(uid,period,kind,dedupe_note,rejected_notes,roaming_notes) VALUES(?,?,?,?,?,?)",
                (
                    uid,
                    today,
                    "daily",
                    cur["dedupe_note"],
                    s.pack(cur["rejected_notes"]),
                    s.pack(cur.get("roaming_notes", [])),
                ),
            )
            c.execute("DELETE FROM push_memory WHERE uid=? AND period=?", (uid, today))
            editor.record_memory(c, uid, items, period=today)
    return {
        "ok": True,
        "count": len(items),
        "dedupeNote": cur["dedupe_note"],
        "rejectedCount": len(cur["rejected_notes"]),
    }


@app.get("/api/week")
def weekly(group: bool = False, u=Depends(user)):
    with s.db() as c:
        if not s.enabled(c, "weekly"):
            raise ValueError("周报已停用")
        return editor.week(c, 0 if group else u["id"])


class LlmConfigForm(Form):
    provider: str = Field(default="deepseek", max_length=32)
    baseUrl: str = Field(default="", max_length=512)
    model: str = Field(default="", max_length=160)
    protocol: str = Field(default="openai", max_length=24)
    apiKey: str = Field(default="", max_length=512)
    autoDaily: bool = True


@app.get("/api/llm/config")
def llm_get(u=Depends(user)):
    return llm.public_config(u["id"])


@app.post("/api/llm/config")
def llm_save(form: LlmConfigForm, u=Depends(user)):
    res = llm.save_config(
        u["id"],
        provider=form.provider,
        base_url=form.baseUrl,
        model=form.model,
        api_key=form.apiKey,
        protocol=form.protocol,
        auto_daily=form.autoDaily,
    )
    if res.get("configured") and res.get("autoDaily"):
        editor.trigger_enrich_user(u["id"], force=True)
    return res


@app.post("/api/llm/test")
def llm_test(u=Depends(user)):
    return llm.test_connection(u["id"])


@app.post("/api/llm/clear")
def llm_clear(u=Depends(user)):
    return llm.clear_config(u["id"])


class SearchEngineForm(Form):
    enabled: bool = False
    apiKey: str = Field(default="", max_length=512)
    clear: bool = False


class SearchConfigForm(Form):
    provider: str = Field(default="", max_length=32)
    apiKey: str = Field(default="", max_length=512)
    engines: dict[str, SearchEngineForm] | None = None
    queries: list[str] = Field(default_factory=list)
    days: int = Field(default=3, ge=1, le=14)
    enabled: bool = True


@app.get("/api/search/config")
def search_get(u=Depends(user)):
    return websearch.public_config(u["id"])


@app.post("/api/search/config")
def search_save(form: SearchConfigForm, u=Depends(user)):
    return websearch.save_config(
        u["id"],
        provider=form.provider,
        api_key=form.apiKey,
        engines={k: v.model_dump() for k, v in form.engines.items()} if form.engines is not None else None,
        queries=form.queries,
        days=form.days,
        enabled=form.enabled,
    )


@app.post("/api/search/test")
def search_test(provider: str = "", u=Depends(user)):
    return websearch.test_connection(u["id"], provider=provider)


@app.post("/api/search/clear")
def search_clear(provider: str = "", u=Depends(user)):
    return websearch.clear_config(u["id"], provider=provider)


@app.post("/api/doc/{doc}/summarize")
def summarize_doc(doc: int, u=Depends(user)):
    return editor.summarize_doc(u["id"], doc)


@app.get("/api/poster/daily")
def daily_poster(scope: str = "mine", u=Depends(user)):
    import poster

    uid = 0 if scope == "group" else u["id"]
    today = s.now().date().isoformat()
    with s.db() as c:
        docs = s.visible(c, u["id"] if scope != "group" else 0)
        cur = editions.latest_daily(c, uid, docs=docs)
        if cur and cur.get("entries"):
            items = []
            for row in cur["entries"]:
                live = docs.get(row["id"], {})
                items.append(
                    {
                        **live,
                        **row,
                        "headline": live.get("headline") or row.get("headline") or "",
                        "summary": live.get("summary") or row.get("summary") or "",
                    }
                )
            date_str = cur.get("period") or today
        else:
            items = editor.selection(c, uid)[0]
            date_str = today
    if not items:
        raise ValueError("当前没有可生成长图的晨报内容")
    title = "研讯 · 课题组晨报" if scope == "group" else "研讯 · 每日科研晨报"
    png = poster.render_brief_png(items, date_str, title=title)
    return Response(
        content=png,
        media_type="image/png",
        headers={"Content-Disposition": f'inline; filename="lab-brief-{date_str}.png"'},
    )


@app.post("/api/analysis")
def analyze(group: bool = False, u=Depends(user)):
    use_personal = (not group) and llm.configured(u["id"])
    with s.db() as c:
        if not s.enabled(c, "weekly"):
            raise ValueError("周报已停用")
        if not use_personal and not s.enabled(c, "summary"):
            raise ValueError("AI 周报未启用，请在「订阅设置」配置个人模型 API")
        report = editor.week(c, 0 if group else u["id"])
    if not report["entries"]:
        raise ValueError("本周暂无活动")
    try:
        return {"result": editor.analyze_week(report, uid=u["id"] if use_personal else None)}
    except ValueError:
        raise
    except Exception as e:
        raise ValueError("模型暂不可用") from e


class Submit(Form):
    topic: str
    title: str = Field(default="", max_length=700)
    url: str = Field(default="", max_length=3000)
    doi: str = Field(default="", max_length=300)
    excerpt: str = Field(default="", max_length=8000)
    public: bool = False
    clue: bool = False
    preprint: bool = False

    def item(self):
        link = labris.url(self.url)
        if self.url and not link:
            raise ValueError("请输入有效 HTTP(S) 链接")
        doi = ""
        if self.doi:
            parsed = labris.dois(self.doi)
            if len(parsed) != 1 or self.topic != "paper" or self.clue:
                raise ValueError("仅论文可指定一个 DOI")
            doi = parsed[0]
            link = "https://doi.org/" + doi
        if not self.title and not link:
            raise ValueError("请提供题名、网址或 DOI")
        return dict(
            topic=self.topic,
            type="clue" if self.clue else self.topic,
            source="组内分享" if self.public else "个人收录",
            title=self.title or doi or link,
            url=link,
            doi=doi,
            excerpt=self.excerpt,
            preprint=self.preprint,
            evidence="成员摘录" if self.excerpt else "仅题录",
            candidates=labris.dois(self.title + " " + self.excerpt) if self.clue else [],
        )


@app.post("/api/submit")
def submit(form: Submit, u=Depends(user)):
    with s.db() as c:
        if not s.enabled(c, "manual") or not s.enabled(c, form.topic):
            raise ValueError("收录或板块已关闭")
        uid = u["id"]
        doc = s.put(c, form.item(), 0 if form.public else uid, "manual:" + str(uid))
        if form.public:
            s.activity(c, uid, doc, "share")
        return {"id": doc}


class Import(Form):
    text: str = Field(max_length=2000000)


@app.post("/api/ris")
def ris(form: Import, confirm: bool = False, u=Depends(user)):
    with s.db() as c:
        if not s.enabled(c, "ris") or not s.enabled(c, "paper"):
            raise ValueError("导入已停用")
        seen = {labris.key(x) for x in s.visible(c, u["id"]).values()}
        records = []
        for obj in labris.parse(form.text):
            if len(records) >= 500:
                raise ValueError("每批最多 500 篇")
            k = labris.key(obj)
            records.append(
                {
                    **obj,
                    "duplicate": k in seen,
                    "missing": [f for f in ("doi", "date", "authors", "journal") if not obj[f]],
                }
            )
            seen.add(k)
            if confirm:
                s.put(c, obj, u["id"], "ris")
        if not records:
            raise ValueError("未找到有效记录")
        return records


@app.post("/api/item/{doc}/{action}")
def interact(doc: int, action: str, u=Depends(user)):
    with s.db() as c:
        if action == "share":
            s.share(c, u["id"], doc)
        elif action in ("save", "unsave"):
            s.activity(c, u["id"], doc, action)
        else:
            raise ValueError("操作无效")
    return {"ok": True}


class DOI(Form):
    doi: str = Field(max_length=250)
    clue: int = 0


@app.post("/api/lookup")
def lookup(form: DOI, u=Depends(user)):
    ds = labris.dois(form.doi)
    if len(ds) != 1:
        raise ValueError("需要一个有效的 DOI")
    with s.db() as c:
        if not s.enabled(c, "crossref"):
            raise ValueError("Crossref 已关闭")
    try:
        return resolve(ds[0])
    except Exception as e:
        raise ValueError("Crossref 未能确认，请保留线索或稍后再试") from e


@app.post("/api/link")
def link(form: DOI, u=Depends(user)):
    obj = lookup(form, u)
    with s.db() as c:
        if form.clue and s.require_doc(c, u["id"], form.clue)["type"] != "clue":
            raise ValueError("需要一条线索")
        doc = s.put(c, obj, u["id"], "resolved")
        if form.clue:
            c.execute("INSERT OR IGNORE INTO links VALUES(?,?,?)", (form.clue, doc, u["id"]))
    return {"id": doc}


def local_setup():
    return (
        not s.DEMO
        and os.getenv("LAB_LOCAL_SETUP") == "1"
        and os.getenv("LAB_BOT") == "1"
        and not os.getenv("WECOM_BOT_ID")
        and not os.getenv("WECOM_BOT_SECRET")
    )


@app.post("/api/admin/connect")
async def connect_bot(request: Request, u=Depends(admin)):
    # Only the loopback launcher permits interactive configuration. Avoid reflecting
    # credentials in framework validation errors, URLs, or persisted settings.
    if (
        not local_setup()
        or request.client.host != "127.0.0.1"
        or request.url.hostname not in ("127.0.0.1", "localhost")
    ):
        raise HTTPException(403, "仅可在本机课题组版配置")
    try:
        data = await request.json()
    except ValueError:
        data = None
    if not isinstance(data, dict) or not all(
        isinstance(data.get(k), str) and 0 < len(data[k].strip()) <= 512 for k in ("bot", "secret")
    ):
        raise ValueError("请填写机器人凭据")
    with s.db() as c:
        wecom.configure(c, data["bot"].strip(), data["secret"].strip())
    return {"ok": True}


@app.post("/api/admin/pair-group")
def pair_group(u=Depends(admin)):
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if wecom.status(c)["state"] != "online" or not u["bound"]:
            raise ValueError("请先连接机器人并完成管理员私聊绑定")
        if interaction.room(c):
            raise ValueError("已有课题组群，请先解除关联")
        return {"token": s.temp_token(c, u["id"], "pair", 600)}


@app.post("/api/admin/detach-group")
def detach_group(u=Depends(admin)):
    if s.DEMO:
        raise ValueError("演示版不能关联群聊")
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        interaction.detach(c)
    return {"ok": True}


@app.post("/api/admin/wecom/test-group-brief")
async def test_group_brief(u=Depends(admin)):
    import delivery

    if s.DEMO:
        raise ValueError("演示版不能向企微群发送消息")
    with s.db() as c:
        st = wecom.status(c)
        if st["state"] != "online":
            raise ValueError("机器人未在线，请先在「配置长连接」中连接机器人")
        if not st["paired"]:
            raise ValueError("尚未关联课题组群")
        if not s.enabled(c, "delivery"):
            raise ValueError("请先在下方功能开关中开启「真实投递」")
        items = editor.selection(c, 0)[0]
    if not items:
        raise ValueError("当前群推荐规则没有匹配到可发送的文章")
    # If the admin has configured a personal LLM, ensure Chinese headlines & bullet summaries for public items.
    if llm.configured(u["id"]):
        await asyncio.to_thread(editor.enrich_user, u["id"], 10, [x["id"] for x in items])
        with s.db() as c:
            docs_u = s.visible(c, u["id"])
            for x in items:
                live = docs_u.get(x["id"])
                if live:
                    if live.get("headline"):
                        x["headline"] = live["headline"]
                    if live.get("summary"):
                        x["summary"] = live["summary"]
    today = s.now().date().isoformat()
    parts = list(delivery.split(items, "daily", today))
    if not parts:
        raise ValueError("当前没有可发送的晨报分段")
    results = []
    for topic, ids, body in parts:
        state = await wecom.send("", topic, body)
        results.append({"topic": topic, "count": len(ids), "state": state})
    ok = sum(1 for r in results if r["state"] == "accepted")
    if not ok:
        raise ValueError("发送未成功，状态：" + "、".join(r["state"] for r in results))
    return {"ok": True, "parts": len(results), "accepted": ok, "results": results}


@app.post("/api/bind")
def bind(u=Depends(user)):
    with s.db() as c:
        if wecom.status(c)["state"] != "online" or u["bound"]:
            raise ValueError("请确认企微机器人已在线且账号未绑定")
        return {"token": s.temp_token(c, u["id"], "bind", 600)}


@app.post("/api/unbind")
def unbind(u=Depends(user)):
    with s.db() as c:
        c.execute("UPDATE users SET wecom=NULL WHERE id=?", (u["id"],))
        c.execute("DELETE FROM tokens WHERE uid=? AND purpose IN ('bind','pair')", (u["id"],))
        c.execute("DELETE FROM wecom_cards WHERE uid=?", (u["id"],))
    return {"ok": True}


@app.post("/api/admin/invite")
def issue(form: Login, u=Depends(admin)):
    if s.DEMO:
        raise ValueError("演示库不创建正式账号")
    with s.db() as c:
        return {"token": invite(c, form.name)}


@app.post("/api/admin/remove/{uid}")
def revoke(uid: int, u=Depends(admin)):
    if s.DEMO or uid == u["id"]:
        raise ValueError("不能移除该账号")
    with s.db() as c:
        c.execute("UPDATE users SET active=0,wecom=NULL WHERE id=? AND admin=0", (uid,))
        c.execute(
            "DELETE FROM wecom_cards WHERE uid=? AND uid IN (SELECT id FROM users WHERE active=0)",
            (uid,),
        )
        c.execute(
            "DELETE FROM tokens WHERE uid=? AND uid IN (SELECT id FROM users WHERE active=0)", (uid,)
        )
        removed = c.execute("SELECT 1 FROM users WHERE id=? AND active=0", (uid,)).fetchone()
    if removed:
        wechrss.logout(uid)
        llm.clear_config(uid)
        websearch.clear_config(uid)
    return {"ok": True}


@app.post("/api/admin/switch/{code}")
def switch(code: str, on: bool, u=Depends(admin)):
    with s.db() as c:
        if code not in s.modules(c):
            raise ValueError("无此模块")
        if on and code == "summary" and not editor.model_ready():
            raise ValueError("尚未配置模型")
        if on and code == "bot" and not wecom.credentials():
            raise ValueError("请先配置企业微信长连接凭据")
        if (
            on
            and code in ("bot", "delivery")
            and (s.DEMO or os.getenv("LAB_" + ("BOT" if code == "bot" else "SEND")) != "1")
        ):
            raise ValueError("未在正式主机授权此功能")
        c.execute("UPDATE switches SET enabled=? WHERE code=?", (on, code))
        if code == "bot" and not on:
            c.execute("DELETE FROM tokens WHERE purpose IN ('pair','bind')")
    return {"ok": True}


@app.post("/api/admin/refresh")
def sync(tasks: BackgroundTasks, code: str = "", u=Depends(admin)):
    if code and code not in SOURCES:
        raise ValueError("来源无效")
    if editor.lock.locked():
        raise ValueError("正在同步，请稍候")
    tasks.add_task(editor.refresh, [code] if code else None)
    return {"ok": True}


@app.post("/api/admin/enrich")
def enrich(u=Depends(admin)):
    try:
        return {"count": editor.enrich()}
    except Exception as e:
        raise ValueError("模型未能完成本批次，已保留原始条目") from e
