"""Lab Brief web application for personal, demo and team use."""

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
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

import labris
import mobile_push
from labbrief import editions, llm, store as s
from labbrief.feeds import github_digest, public_wechat, topic_plan, websearch, wechat_articles, wechrss, wx_directory, wxfeeds
from labbrief.feeds.sources import resolve, topic_terms
from labbrief.notifications import interaction, wecom
from labbrief.papers import paper_actions, reading_notes
from labbrief.routes import backups, data_management, journal_subscriptions, updates, weread
from labbrief import __version__
from labbrief.recommendations import (
    adaptive_weights,
    discovery,
    editor,
    reading_feedback,
    reading_insights,
    research_projects,
    semantic,
)
from labbrief.zotero import zotero_learning, zotero_local, subscriptions as zotero_subscriptions

COOKIE = "lab_" + s.mode()


@asynccontextmanager
async def lifespan(app):
    s.init()
    if s.PERSONAL:
        # Reopening the desktop app requires the new launcher's link.
        with s.db() as c:
            c.execute("DELETE FROM tokens WHERE purpose='session'")
    tasks = []
    if os.getenv("LAB_JOBS") == "1" and not s.trial():
        from labbrief.notifications.delivery import worker

        tasks.append(asyncio.create_task(worker()))
    if s.mode() == "team" and os.getenv("LAB_BOT") == "1":
        from labbrief.notifications.wecom import listen

        tasks.append(asyncio.create_task(listen()))
    yield
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(backups.PersonalRequests)
app.state.papers = paper_actions.PaperChoices()
app.mount("/assets", StaticFiles(directory=s.ROOT / "static"), name="assets")


def require_collaboration():
    if s.PERSONAL:
        raise HTTPException(403, "个人版不提供课题组协作或企业微信投递")


collaboration = APIRouter(dependencies=[Depends(require_collaboration)])


@app.middleware("http")
async def access(req: Request, call_next):
    host = req.headers.get("host", "").lower().split(":")[0]
    if s.PERSONAL and (host != "127.0.0.1" or not req.client or req.client.host != "127.0.0.1"):
        return Response(status_code=403)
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
        if s.trial() and req.url.path not in {
            "/api/rules", "/api/query-preview", "/api/admin/refresh", "/api/reading/check",
            "/api/learning/preview", "/api/learning/apply", "/api/learning/enabled",
            "/api/learning/clear", "/api/learning/watch", "/api/journals/search",
            "/api/journals/follow", "/api/journals/unfollow", "/api/ris",
        }:
            return JSONResponse({"detail": "体验模式仅供试用订阅，请在主窗口操作。"}, status_code=403)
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
    return JSONResponse({"detail": str(err)[:200]}, 403 if isinstance(err, paper_actions.WantRequired) else 400)


@app.exception_handler(RequestValidationError)
async def invalid_input(req, err):
    # The default 422 response includes raw invalid fields, potentially the SendKey.
    if req.url.path == "/api/mobile/config":
        return JSONResponse({"detail": "请检查微信推送设置和 SendKey 格式。"}, 422)
    return await request_validation_exception_handler(req, err)


@app.get("/")
def home():
    return FileResponse(s.ROOT / "static" / "index.html")


@app.get("/desktop/start")
def desktop_start(request: Request):
    if not s.PERSONAL:
        raise HTTPException(404)
    expected = os.getenv("LAB_DESKTOP_TOKEN")
    supplied = request.query_params.get("token", "")
    if not expected or not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(403, "启动链接已失效，请重新打开研讯")
    with s.db() as c:
        c.execute(
            "DELETE FROM tokens WHERE digest=? AND purpose='session'",
            (s.sha(request.cookies.get(COOKIE, "")),),
        )
        session = s.temp_token(c, 1, "session", 365 * 86400)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(COOKIE, session, httponly=True, samesite="strict")
    return response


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
    if group:
        require_collaboration()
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
        "personal": s.PERSONAL,
        "preview": os.getenv("LAB_TEAM_PREVIEW") == "1",
        "jobs": os.getenv("LAB_JOBS") == "1",
    }


@collaboration.post("/api/login")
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
    search_sources: list[Literal["openalex", "arxiv"]] | None = None
    track_citations: StrictBool | None = None
    find_similar: StrictBool | None = None
    search_mode: Literal["default", "literal", "bilingual"] | None = None
    query_terms: list[str] | None = Field(default=None, max_length=18)
    daily: bool
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    weekly: bool
    week_ai: bool = False
    week_day: int = Field(ge=0, le=6)
    week_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    skip_group: bool = False
    cards: bool = False
    smart_curate: bool = Field(default_factory=lambda: not s.PERSONAL)
    profile: str = Field(default="", max_length=1200)

    def checked(self):
        if set(self.topics) != set(s.TOPICS):
            raise ValueError("板块不全")
        for t in self.topics.values():
            if set(w.casefold() for w in t.exclude) & set(w.casefold() for w in t.must + t.any):
                raise ValueError("关注词与排除词有冲突")
        if self.search_mode and self.search_mode != "default" and self.query_terms:
            clean = topic_terms(self.query_terms)
            if len(clean) != len(self.query_terms):
                raise ValueError("请使用简短、不重复的公开检索词，每词最多 80 字，勿含邮箱或链接。")
            self.query_terms = clean
        return self.model_dump(exclude={"search_sources"}, exclude_none=True)


def recommendation_reason(item, ranking):
    reason = item["reason"]
    for label, scores in ranking.components():
        if item["id"] in scores:
            delta = scores[item["id"]][0]
            reason += f" · {label} {delta:+g}" if delta else f" · {label}持平"
    if item.get("exploration"):
        reason += " · 探索推荐"
    return reason


@app.get("/api/dashboard")
def dashboard(u=Depends(user)):
    uid = u["id"]
    with s.db() as c:
        docs = s.visible(c, uid)
        active = s.modules(c)
        ranking = editor.Ranking(c, uid, docs)
        mine, reasons = editor.selection(c, uid, items=docs, ranking=ranking)
        shared_docs = {} if s.PERSONAL else s.visible(c, 0)
        group = [] if s.PERSONAL else editor.selection(c, 0, items=shared_docs)[0]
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
            current = mobile_push.desktop_edition(c, uid, today, "daily", docs)
        logs = [
            dict(r)
            for r in c.execute(
                """SELECT period,kind,state,channel,updated,error,body FROM deliveries
            WHERE uid=? ORDER BY updated DESC,part LIMIT 50""",
                (uid,),
            )
        ]
        today_docs = [
            docs[e["id"]] for e in (current or {}).get("entries", [])
            if e.get("id") in docs and not docs[e["id"]]["activity"].get("dismiss")
        ]
        checked_imgs = {r[0] for r in c.execute("SELECT doc FROM doc_images")}
        cur = editor.get_curation(c, uid, today)
        user_rules = s.rules(c, uid)
        needs_curate = bool(
            user_rules.get("smart_curate", True) and llm.configured(uid) and not cur
        )
        needs_enrich = needs_curate or any(
            (
                not (i.get("summary") and i.get("headline"))
                and (editor._can_summarize(i) or i.get("doi") or i.get("wx"))
            )
            or (
                not i.get("private")
                and not i.get("image")
                and i.get("url")
                and i["id"] not in checked_imgs
            )
            for i in [*mine, *today_docs]
            if not (s.PERSONAL and editor.wechat_post(i))
        )
        if needs_enrich:
            editor.trigger_enrich_user(uid, extra_ids=[i["id"] for i in today_docs])
        names, providers, _ = wx_directory.directory() if s.PERSONAL else (wxfeeds.catalog(), {}, {})
        view = {
            "user": u,
            "demo": s.DEMO,
            "personalMode": s.PERSONAL,
            "ablesci": ablesci_status(c) if s.PERSONAL else None,
            "time": s.stamp(),
            "items": list(docs.values()),
            "wechat": {
                "catalog": names,
                "subscriptions": wxfeeds.subscriptions(c, uid),
                "pending": wxfeeds.pending(c, uid) if wechrss.enabled() else [],
                "wechrss": wechrss.status(uid),
            },
            "rules": user_rules,
            "defaultProfile": s.GENERAL_PROFILE if s.PERSONAL else s.DEFAULT_PROFILE,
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
            "personal": [dict(id=i["id"], reason=recommendation_reason(i, ranking),
                              **({"basis": i["reason"], "exploration": i.get("exploration")} if s.PERSONAL else {}))
                         for i in mine],
            "today": current,
            "rejected": reasons,
            "group": public,
            "board": board,
            "modules": active,
            "sources": [
                {"code": k, "name": v[0], "topic": v[1], "kind": v[3]}
                for k, v in s.source_catalog(c).items()
            ],
            "health": [dict(r) for r in c.execute("SELECT * FROM health")],
            "logs": logs,
            "editions": editions.index(c, uid),
            "groupEditions": [] if s.PERSONAL else editions.index(c, 0),
            "refreshing": editor.lock.locked(),
            "enriching": editor.is_enriching(uid),
            "model": editor.model_ready(uid),
            "llm": model_settings(uid),
            "websearch": websearch.public_config(uid),
            "jobs": os.getenv("LAB_JOBS") == "1",
            "version": __version__,
            "trial": s.trial(),
            "desktop": hasattr(app.state, "start_trial"),
            "zoteroChanges": zotero_subscriptions.changes(c) if s.PERSONAL else None,
            "wecom": (
                {"state": "disabled", "paired": False, "setup": False}
                if s.PERSONAL else wecom.status(c)
            ),
            "outbound": s.can_deliver(c, uid),
            "groupOutbound": s.can_deliver(c, 0),
            "pairedDelivery": not s.PERSONAL and os.getenv("LAB_SEND_GROUP") == "1",
            "previewMode": os.getenv("LAB_TEAM_PREVIEW") == "1",
        }
        if s.PERSONAL:
            view["discovery"] = discovery.status(c, docs, user_rules, active, ranking)
            view["github"] = github_digest.snapshot(c)
            view["wechat"]["builtins"] = wxfeeds.builtins(active)
            view["wechat"]["providers"] = providers
            if ranking.groups is not None:
                groups = ranking.groups
                view["projects"] = groups.projects
                view["recommendations"] = dict(semantic=ranking.use_semantic, explore=ranking.explore)
                for doc, project in groups.by_doc.items():
                    docs[doc].update(projectId=project, projectManual=doc in groups.manual,
                                     relatedProjects=groups.related.get(doc, []))
            collected = {row[0] for row in c.execute(
                "SELECT doc FROM evidence WHERE owner=? AND source IN ('ris','resolved',?)",
                (uid, f"manual:{uid}"),
            )}
            editor.mark_library(docs, user_rules, active, collected, ranking)
            if uid == 1:
                mobile_push.library_guides(c, docs)
                view["autoGuides"] = mobile_push.auto_guide_status(c)
            for doc, (_, labels) in ranking.zotero.items():
                docs[doc]["learning"] = labels
            for doc, (bonus, labels) in ranking.feedback.items():
                if not editor.reading_exclusion(docs[doc]):
                    docs[doc]["feedback"] = {"bonus": bonus, "reasons": labels}
            for key, scores in (("adaptive", ranking.adaptive), ("semantic", ranking.semantic)):
                for doc, (bonus, labels) in scores.items():
                    if doc not in reasons or reasons[doc] in ("超出条数", "未入选本期精筛"):
                        docs[doc][key] = {"bonus": bonus, "reasons": labels}
            view["feedbackCounts"] = reading_feedback.counts(docs)
            view.update(groupLogs=[], members=[])
        elif u["admin"]:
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


@collaboration.post("/api/wechrss/login/start")
def wechrss_login_start(u=Depends(user)):
    return wechrss.start_login(u["id"])


@collaboration.post("/api/wechrss/login/cancel")
def wechrss_login_cancel(u=Depends(user)):
    return wechrss.cancel_login(u["id"])


@collaboration.post("/api/wechrss/logout")
def wechrss_logout(u=Depends(user)):
    return wechrss.logout(u["id"])


@collaboration.post("/api/wechrss/follow")
def wechrss_follow(form: WechRssLink, u=Depends(user)):
    return wechrss.subscribe(u["id"], form.link, form.topic)


@collaboration.post("/api/wechrss/forget")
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
def refresh_catalog(auto: bool = False, u=Depends(user)):
    if s.PERSONAL:
        failed = wx_directory.refresh(automatic=auto)
        names, providers, _ = wx_directory.directory()
        return {"count": len(names), "failed": failed, "catalog": names, "providers": providers}
    return {"count": len(wxfeeds.catalog(update=True))}


@app.post("/api/wechat/mark/{doc}")
def mark_ad(doc: int, hide: bool, u=Depends(user)):
    with s.db() as c:
        if not s.require_doc(c, u["id"], doc).get("wx"):
            raise ValueError("仅可标记公众号文章")
        c.execute("INSERT OR REPLACE INTO wx_marks VALUES(?,?,?)", (u["id"], doc, int(hide)))
    return {"ok": True}


def personal_user(u=Depends(user)):
    if not s.PERSONAL:
        raise HTTPException(403, "此功能仅在个人版提供")
    return u


def reading_owner(u=Depends(personal_user)):
    if u["id"] != 1:
        raise HTTPException(403, "仅限本机个人账户使用。")
    return u


class GitHubSettings(Form):
    weekly: StrictBool
    mobile: StrictBool
    introductions: StrictBool = False
    repos: list[str] = Field(max_length=8)
    mode: Literal["daily", "weekly", "releases"] = "daily"


@app.get("/api/github")
def github_report(u=Depends(reading_owner)):
    with s.db() as c:
        return github_digest.snapshot(c)


@app.post("/api/github")
def save_github(form: GitHubSettings, u=Depends(reading_owner)):
    with s.db() as c:
        github_digest.configure(c, **form.model_dump())
        return github_digest.snapshot(c)


@app.post("/api/github/refresh")
def refresh_github(tasks: BackgroundTasks, u=Depends(reading_owner)):
    github_digest.refresh(force=True, generate=False)
    with s.db() as c:
        view = github_digest.snapshot(c)
        if github_digest.needs_guide(c):
            tasks.add_task(github_digest.introduce_week)
            view["generating"] = True
        return view


class PostVote(Form):
    vote: Literal[-1, 0, 1]


@app.post("/api/wechat/posts/{doc}/vote")
def vote_post(doc: int, form: PostVote, u=Depends(reading_owner)):
    with s.db() as c:
        if not editor.wechat_post(s.require_doc(c, 1, doc)):
            raise ValueError("该条目不是科研公众号文章。")
        if form.vote:
            c.execute("INSERT OR REPLACE INTO wx_post_votes(doc,vote,updated) VALUES(?,?,?)",
                      (doc, form.vote, s.stamp()))
        else:
            c.execute("DELETE FROM wx_post_votes WHERE doc=?", (doc,))
    return {"vote": form.vote}


@app.post("/api/related/{doc}")
def find_related(doc: int, u=Depends(reading_owner)):
    return discovery.lookup(doc)


class QueryPreview(Form):
    words: list[str] = Field(max_length=80)
    interests: list[str] = Field(default_factory=list, max_length=80)
    bilingual: StrictBool = False


@app.post("/api/query-preview")
def preview_query(form: QueryPreview, u=Depends(reading_owner)):
    if any(len(v) > 160 for v in [*form.words, *form.interests]):
        raise ValueError("每个检索词最多 80 字。")
    result = topic_plan.preview(form.words, bilingual=form.bilingual)
    result["support"] = semantic.support_terms(form.interests or form.words)
    return result


class ArticleLink(Form):
    link: str = Field(min_length=1, max_length=4096)


class ArticleBookmark(ArticleLink):
    title: str = Field(default="", max_length=700)


class PublicRSS(Form):
    url: str = Field(min_length=1, max_length=2048)


@app.post("/api/wechat/rss")
def subscribe_public_rss(form: PublicRSS, u=Depends(reading_owner)):
    return public_wechat.subscribe(form.url)


@app.post("/api/wechat/resolve")
def resolve_wechat(form: ArticleLink, u=Depends(reading_owner)):
    return wechat_articles.resolve(form.link)


@app.post("/api/wechat/bookmark")
def bookmark_wechat(form: ArticleBookmark, u=Depends(reading_owner)):
    return wechat_articles.bookmark(form.link, form.title)


@app.post("/api/wechat/{action}")
def manage_feed(action: str, form: FeedAction, u=Depends(user)):
    return wxfeeds.change(u["id"], form.feed, action, form.topic)


@app.get("/api/edition/{kind}/{period}")
def edition(kind: str, period: str, group: bool = False, u=Depends(user)):
    with s.db() as c:
        return mobile_push.desktop_edition(c, audience(u, group), period, kind)


@app.post("/api/rules")
def update_rules(form: Rules, group: bool = False, preview: bool = False, u=Depends(user)):
    uid = audience(u, group)
    if group and not u["admin"]:
        raise HTTPException(403, "群规则仅管理员可修改")
    prefs = form.checked()
    if not s.PERSONAL and (form.track_citations is not None or form.find_similar is not None):
        raise ValueError("引文与相似论文仅在个人版提供。")
    if not s.PERSONAL and (form.search_mode or form.query_terms):
        raise ValueError("仅个人版支持设置公开检索词。")
    if form.search_mode in (None, "default"):
        prefs.pop("query_terms", None)
        prefs.pop("search_mode", None)
    with s.db() as c:
        if not preview:
            paper = prefs["topics"]["paper"]
            words = prefs.get("query_terms") or paper["any"]
            if (s.PERSONAL and (s.enabled(c, "topic_search") or prefs.get("search_mode")) and paper["enabled"]
                    and words and not topic_terms(words)
                    and (form.search_sources if form.search_sources is not None
                         else (s.enabled(c, "openalex") or s.enabled(c, "arxiv")))):
                raise ValueError("请填写简短的中英文检索词，勿粘贴链接、邮箱或密钥。")
            if form.search_sources is not None:
                if not s.PERSONAL or not (s.enabled(c, "topic_search") or prefs.get("search_mode")):
                    raise ValueError("当前资料库使用固定信息源")
                c.executemany("UPDATE switches SET enabled=? WHERE code=?",
                              [(name in form.search_sources, name) for name in ("openalex", "arxiv")])
            s.save_rules(c, uid, prefs)
            if uid:
                c.execute("DELETE FROM curations WHERE uid=? AND period=?", (uid, s.now().date().isoformat()))
        docs = s.visible(c, uid)
        ranking = editor.Ranking(c, uid, docs)
        items, reject = editor.selection(c, uid, prefs, items=docs, ranking=ranking)
        return {
            "items": [dict(id=i["id"], title=i["title"],
                           reason=recommendation_reason(i, ranking)) for i in items],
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
        c.execute("BEGIN IMMEDIATE")
        docs = s.visible(c, uid)
        items = editor.selection(c, uid, items=docs)[0]
        if editions.recorded(c, uid, today, "daily"):
            if s.PERSONAL:
                # Keep the first delivery time, feedback attribution and cooldown intact.
                return {"ok": True, "count": len(items), "previewIds": [item["id"] for item in items]}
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
        return editor.week(c, audience(u, group))


class LlmConfigForm(Form):
    provider: str = Field(default="deepseek", max_length=32)
    baseUrl: str = Field(default="", max_length=512)
    model: str = Field(default="", max_length=160)
    protocol: str = Field(default="openai", max_length=24)
    apiKey: str = Field(default="", max_length=512)
    autoDaily: bool = Field(default_factory=lambda: not s.PERSONAL)


def model_settings(uid):
    config = llm.public_config(uid)
    if s.PERSONAL and not config["configured"]:
        config["autoDaily"] = False
    return config


@app.get("/api/llm/config")
def llm_get(u=Depends(user)):
    return model_settings(u["id"])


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
    llm.clear_config(u["id"])
    return model_settings(u["id"])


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
    from labbrief import poster

    uid = audience(u, scope == "group")
    today = s.now().date().isoformat()
    with s.db() as c:
        docs = s.visible(c, uid)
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
    uid = audience(u, group)
    use_personal = (not group) and llm.configured(u["id"])
    with s.db() as c:
        if not s.enabled(c, "weekly"):
            raise ValueError("周报已停用")
        if not use_personal and not s.enabled(c, "summary"):
            raise ValueError("AI 周报未启用，请在「订阅设置」配置个人模型 API")
        report = editor.week(c, uid)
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
            evidence=("个人摘录" if s.PERSONAL else "成员摘录") if self.excerpt else "仅题录",
            candidates=labris.dois(self.title + " " + self.excerpt) if self.clue else [],
        )


@app.post("/api/submit")
def submit(form: Submit, u=Depends(user)):
    if form.public:
        require_collaboration()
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
def interact(doc: int, action: str, u=Depends(user), clear_rating: int | None = None):
    with s.db() as c:
        if action == "share":
            require_collaboration()
            s.share(c, u["id"], doc)
        elif action in ("save", "unsave"):
            s.activity(c, u["id"], doc, action)
        elif action in ("want", "read", "unmark", "dismiss", "restore"):
            personal_user(u)
            s.mark_reading(c, u["id"], doc, action, clear_rating=clear_rating)
        else:
            raise ValueError("操作无效")
    return {"ok": True}


class AutoGuideSetting(Form):
    enabled: StrictBool


@app.get("/api/library/auto")
def auto_guide_status(u=Depends(reading_owner)):
    with s.db() as c:
        return mobile_push.auto_guide_status(c)


@app.post("/api/library/auto")
def save_auto_guides(form: AutoGuideSetting, u=Depends(reading_owner)):
    return mobile_push.configure_auto_guides(form.enabled)


class LibraryTranslation(Form):
    docs: list[Annotated[int, Field(strict=True, gt=0, lt=2**63)]] = Field(min_length=1, max_length=5)


@app.post("/api/library/translate")
def translate_library(form: LibraryTranslation, u=Depends(reading_owner)):
    return mobile_push.translate_library(form.docs)


@app.post("/api/edition/daily/{period}/translate")
def translate_daily(period: str, u=Depends(personal_user)):
    if u["id"] != 1:
        raise HTTPException(403, "仅限本人晨报")
    mobile_push.translate_edition(period)
    return edition("daily", period, False, u)


class PaperRating(Form):
    rating: int = Field(strict=True, ge=0, le=5)


@app.post("/api/reading/rating/{doc}")
def paper_rating(doc: int, form: PaperRating, u=Depends(personal_user)):
    with s.db() as c:
        s.rate_paper(c, u["id"], doc, form.rating)
    return {"ok": True}


def ablesci_status(c):
    """Local reminders only. Opening AbleSci does not confirm a check-in or request."""
    today = s.now().date().isoformat()
    checked = c.execute("SELECT 1 FROM ablesci_checkins WHERE day=?", (today,)).fetchone()
    rows = c.execute("SELECT doc,state,updated FROM ablesci_requests ORDER BY updated DESC, doc DESC")
    return {"today": today, "checked": bool(checked), "items": [dict(row) for row in rows]}


@app.get("/api/ablesci")
def ablesci_list(u=Depends(personal_user)):
    with s.db() as c:
        return ablesci_status(c)


class CheckIn(Form):
    date: str = Field(max_length=10)
    checked: StrictBool


@app.post("/api/ablesci/checkin")
def ablesci_checkin(form: CheckIn, u=Depends(personal_user)):
    if form.date != s.now().date().isoformat():
        raise ValueError("日期已切换，请刷新科研通页面后再标记。")
    with s.db() as c:
        if form.checked:
            c.execute("INSERT OR IGNORE INTO ablesci_checkins VALUES(?)", (form.date,))
        else:
            c.execute("DELETE FROM ablesci_checkins WHERE day=?", (form.date,))
        return ablesci_status(c)


class HelpState(Form):
    state: Literal["pending", "posted", "received", "remove"]


@app.post("/api/ablesci/request/{doc}")
def ablesci_request(doc: int, form: HelpState, u=Depends(personal_user)):
    with s.db() as c:
        if form.state == "remove":
            c.execute("DELETE FROM ablesci_requests WHERE doc=?", (doc,))
        else:
            item = s.require_doc(c, u["id"], doc)
            if item["type"] != "paper":
                raise ValueError("请先关联原始论文，再从论文详情发起求助。")
            c.execute("INSERT OR REPLACE INTO ablesci_requests VALUES(?,?,?)", (doc, form.state, s.stamp()))
        return ablesci_status(c)


def reading_source(doc: int, u=Depends(personal_user)):
    with s.db() as c:
        return s.require_doc(c, u["id"], doc)


def wanted_source(obj=Depends(reading_source)):
    paper_actions.require_wanted(obj)
    return obj


class ZoteroSelection(Form):
    collection: str = Field(pattern=r"^([A-Z0-9]{8})?$")
    preview: str = Field(pattern=r"^[a-f0-9]{64}$")


@app.post("/api/zotero/{doc}/prepare")
def zotero_prepare(obj=Depends(reading_source)):
    return zotero_local.transfer(obj)


@app.post("/api/zotero/{doc}/save")
def zotero_save(form: ZoteroSelection, obj=Depends(reading_source)):
    return zotero_local.transfer(obj, form)


@app.get("/api/zotero/{doc}/ris")
def zotero_ris(obj=Depends(reading_source)):
    return zotero_local.ris(obj)


@app.post("/api/zotero/open/{key}")
def zotero_open(key: str, u=Depends(personal_user)):
    zotero_local.open_item(key)
    return {"ok": True}


class ReadingBatch(Form):
    ids: list[Annotated[int, Field(strict=True, gt=0, lt=2**63)]] = Field(min_length=1, max_length=10)


class NoteDirectory(Form):
    folder: str = Field(max_length=4096)


class MobileConfig(Form):
    sendkey: str = Field(default="", max_length=256)
    enabled: StrictBool
    format: Literal["links", "digest", "review", "deepseek"] = "links"
    wechatPosts: StrictBool = False
    wechatSubscriptions: StrictBool = False
    wechatGuides: StrictBool = False


@app.get("/api/reading/insights")
def insights(days: int = 28, project: int | None = None, u=Depends(reading_owner)):
    with s.db() as c:
        # Read marks and issues from the same snapshot, even during a sync.
        c.execute("BEGIN")
        return reading_insights.report(c, days, project)


ProjectId = Annotated[int, Field(ge=0, le=2**63 - 1, strict=True)]


class ProjectForm(Form):
    id: ProjectId = 0
    name: str = Field(min_length=1, max_length=40)
    terms: list[Annotated[str, Field(max_length=60)]] = Field(default_factory=list, max_length=24)


class PaperProject(Form):
    project: ProjectId | None


class RecommendationOptions(Form):
    semantic: StrictBool
    explore: StrictBool


@app.post("/api/reading/projects")
def save_project(form: ProjectForm, u=Depends(reading_owner)):
    with s.db() as c:
        return dict(ok=True, id=research_projects.save(c, form.id, form.name, form.terms))


@app.post("/api/reading/projects/{project}/remove")
def remove_project(project: int, u=Depends(reading_owner)):
    with s.db() as c:
        if not 0 < project < 2**63 or not c.execute("DELETE FROM research_projects WHERE id=?", (project,)).rowcount:
            raise ValueError("项目已不存在，请刷新。")
    return {"ok": True}


@app.post("/api/reading/project/{doc}")
def assign_project(doc: int, form: PaperProject, u=Depends(reading_owner)):
    if not 0 < doc < 2**63:
        raise ValueError("无效的论文编号。")
    with s.db() as c:
        research_projects.assign(c, doc, form.project)
    return {"ok": True}


@app.post("/api/reading/recommendations")
def set_recommendations(form: RecommendationOptions, u=Depends(reading_owner)):
    with s.db() as c:
        c.executemany("UPDATE switches SET enabled=? WHERE code=?",
                      [(form.semantic, "semantic"), (form.explore, "explore")])
    return {"ok": True}


@app.get("/api/reading/settings")
def reading_settings(u=Depends(personal_user)):
    return {"notes": reading_notes.settings(), "mobile": mobile_push.public_config()}


@app.post("/api/reading/pick")
def reading_pick(u=Depends(personal_user)):
    pick = getattr(app.state, "pick_folder", None)
    if not pick:
        raise ValueError("当前窗口不能选择目录，请粘贴本机绝对路径。")
    return {"folder": pick()}


@app.post("/api/reading/notes")
def reading_config(form: NoteDirectory, u=Depends(personal_user)):
    return reading_notes.configure(form.folder)


@app.post("/api/reading/check")
def reading_check(form: ReadingBatch, u=Depends(personal_user)):
    with s.db() as c:
        objects = [s.require_doc(c, u["id"], doc) for doc in dict.fromkeys(form.ids)]
    zotero = zotero_local.status_many(objects)
    notes = reading_notes.status_many(objects)
    return {"items": {doc: {"zotero": item, "note": notes[doc]} for doc, item in zotero.items()}}


def verified_zotero_key(obj):
    match = zotero_local.status_many([obj])[str(obj["id"])]
    return match["key"] if match["state"] == "existing" else ""


@app.post("/api/reading/note/{doc}")
def reading_note(obj=Depends(reading_source)):
    return reading_notes.save_or_open(obj, verified_zotero_key(obj))


@app.get("/api/reading/export/{doc}")
def reading_export(obj=Depends(reading_source)):
    return reading_notes.render(obj, verified_zotero_key(obj))


@app.post("/api/reading/oa/{doc}")
def reading_oa(obj=Depends(wanted_source)):
    return app.state.papers.lookup(obj)


class PaperBrowser(Form):
    browser: Literal["default", "edge"]


class PaperChoice(Form):
    ticket: str = Field(pattern=r"^[0-9a-f]{48}$")


def desktop_dialog(name):
    pick = getattr(app.state, name, None)
    if not pick:
        raise ValueError("请在 Windows 桌面版中选择文件或目录。")
    return pick


@app.post("/api/reading/institution/{doc}")
def paper_institution(form: PaperBrowser, obj=Depends(wanted_source)):
    return paper_actions.institution(obj, form.browser)


@app.post("/api/reading/download/{doc}")
def paper_download(form: PaperChoice, obj=Depends(wanted_source)):
    return app.state.papers.download(obj, form.ticket, desktop_dialog("pick_folder"))


@app.post("/api/reading/pdf/{doc}/pick")
def paper_pick(obj=Depends(reading_source)):
    return app.state.papers.preview(obj, desktop_dialog("pick_pdf"))


@app.post("/api/reading/pdf/{doc}/attach")
def paper_attach(form: PaperChoice, obj=Depends(reading_source)):
    return app.state.papers.attach(obj, form.ticket)


class LearningScope(Form):
    collection: str = Field(default="", pattern=r"^([A-Z0-9]{8})?$")


class LearningWatch(Form):
    watch: Literal["off", "review", "append"] = "off"


class LearningApproval(LearningWatch):
    token: str = Field(pattern=r"^[a-f0-9]{48}$")


class LearningToggle(Form):
    enabled: StrictBool


@app.get("/api/reading/weights")
def reading_weights(project: int | None = None, u=Depends(reading_owner)):
    with s.db() as c:
        c.execute("BEGIN")
        docs = s.visible(c, u["id"])
        groups = research_projects.Groups(c, docs)
        if project is None:
            report = adaptive_weights.report(c, docs, groups)
        else:
            report = adaptive_weights.report(c, groups.subset(project))
            for row in report["topics"] + report["sources"]:
                row["projectId"] = project
        return dict(enabled=s.enabled(c, "adaptive"), **report)


@app.post("/api/reading/weights")
def set_reading_weights(form: LearningToggle, u=Depends(reading_owner)):
    with s.db() as c:
        c.execute("UPDATE switches SET enabled=? WHERE code='adaptive'", (form.enabled,))
    return {"ok": True, "enabled": form.enabled}


# One local user and one window. Only the latest preview can be applied.
learning_lock = Lock()
app.state.learning_preview = None


@app.get("/api/learning")
def learning_current(u=Depends(personal_user)):
    with s.db() as c:
        return s.learning_state(c)


@app.get("/api/learning/collections")
def learning_collections(u=Depends(personal_user)):
    return {"collections": zotero_learning.collections()}


def learning_changes(c, uid, profile):
    docs = s.visible(c, uid)
    prefs = s.rules(c, uid)
    prefs["smart_curate"] = False
    ranking = editor.Ranking(c, uid, docs)

    def positions(signals):
        ranking.zotero = signals
        rows, _ = editor.selection(c, uid, prefs, items=docs, ranking=ranking)
        papers = (x["id"] for x in rows if x["type"] == "paper")
        return {doc: rank for rank, doc in enumerate(papers, 1)}

    before = positions(ranking.zotero)
    signals = editor.learning_signals(c, uid, docs, profile, groups=ranking.groups)
    after = positions(signals)
    changes = []
    for doc in after | before:
        if before.get(doc) != after.get(doc) or doc in signals:
            bonus, reasons = signals.get(doc, (0, []))
            changes.append(dict(id=doc, title=docs[doc]["title"], before=before.get(doc),
                                after=after.get(doc), reasons=reasons, bonus=bonus))
    return changes


@app.post("/api/learning/preview")
def learning_preview(form: LearningScope, u=Depends(personal_user)):
    with learning_lock:
        app.state.learning_preview = None
        profile = zotero_learning.learn(form.collection)
        profile["learnedAt"] = s.stamp()
        profile["directions"] = zotero_subscriptions.suggestions(profile)
        with s.db() as c:
            changes = learning_changes(c, u["id"], profile)
        token = secrets.token_hex(24)
        app.state.learning_preview = (s.DB, token, profile)
        return {"preview": profile, "token": token, "changes": changes}


@app.post("/api/learning/apply")
def learning_apply(form: LearningApproval, u=Depends(personal_user)):
    with learning_lock:
        pending = app.state.learning_preview
        if not pending or pending[0] != s.DB or not hmac.compare_digest(pending[1], form.token):
            raise ValueError("预览已失效，请重新学习并核对结果。")
        with s.db() as c:
            if form.watch != "off":
                zotero_subscriptions.configure(pending[2], form.watch)
            c.execute("INSERT OR REPLACE INTO zotero_profile VALUES(1,1,?)", (s.pack(pending[2]),))
            result = s.learning_state(c)
        app.state.learning_preview = None
        return result


@app.post("/api/learning/watch")
def learning_watch(form: LearningWatch, u=Depends(personal_user)):
    with learning_lock, s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        profile = s.learning_state(c)["active"]
        if not profile:
            raise ValueError("请先启用学习结果。")
        profile["watch"] = form.watch
        profile.pop("checked", None)
        c.execute("UPDATE zotero_profile SET profile=? WHERE uid=1", (s.pack(profile),))
        return s.learning_state(c)


@app.post("/api/learning/enabled")
def learning_enabled(form: LearningToggle, u=Depends(personal_user)):
    with learning_lock, s.db() as c:
        if not c.execute("UPDATE zotero_profile SET enabled=? WHERE uid=1", (form.enabled,)).rowcount:
            raise ValueError("请先从 Zotero 学习并确认应用。")
        app.state.learning_preview = None
        return s.learning_state(c)


@app.post("/api/learning/clear")
def learning_clear(u=Depends(personal_user)):
    with learning_lock, s.db() as c:
        c.execute("DELETE FROM zotero_profile")
        app.state.learning_preview = None
        return s.learning_state(c)


@app.post("/api/mobile/config")
def mobile_config(form: MobileConfig, u=Depends(personal_user)):
    return mobile_push.configure(form.sendkey, form.enabled, form.format, form.wechatPosts,
                                 form.wechatSubscriptions, form.wechatGuides)


@app.post("/api/mobile/clear")
def mobile_clear(u=Depends(personal_user)):
    return mobile_push.clear()


@app.post("/api/mobile/test")
def mobile_test(u=Depends(personal_user)):
    return mobile_push.test()


@app.post("/api/mobile/today")
def mobile_today(u=Depends(personal_user)):
    return mobile_push.push_today()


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
        s.mode() == "team"
        and os.getenv("LAB_LOCAL_SETUP") == "1"
        and os.getenv("LAB_BOT") == "1"
        and not os.getenv("WECOM_BOT_ID")
        and not os.getenv("WECOM_BOT_SECRET")
    )


@collaboration.post("/api/admin/connect")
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


@collaboration.post("/api/admin/pair-group")
def pair_group(u=Depends(admin)):
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if wecom.status(c)["state"] != "online" or not u["bound"]:
            raise ValueError("请先连接机器人并完成管理员私聊绑定")
        if interaction.room(c):
            raise ValueError("已有课题组群，请先解除关联")
        return {"token": s.temp_token(c, u["id"], "pair", 600)}


@collaboration.post("/api/admin/detach-group")
def detach_group(u=Depends(admin)):
    if s.DEMO:
        raise ValueError("演示版不能关联群聊")
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        interaction.detach(c)
    return {"ok": True}


@collaboration.post("/api/admin/wecom/test-group-brief")
async def test_group_brief(u=Depends(admin)):
    from labbrief.notifications import delivery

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


@collaboration.post("/api/bind")
def bind(u=Depends(user)):
    with s.db() as c:
        if wecom.status(c)["state"] != "online" or u["bound"]:
            raise ValueError("请确认企微机器人已在线且账号未绑定")
        return {"token": s.temp_token(c, u["id"], "bind", 600)}


@collaboration.post("/api/unbind")
def unbind(u=Depends(user)):
    with s.db() as c:
        c.execute("UPDATE users SET wecom=NULL WHERE id=?", (u["id"],))
        c.execute("DELETE FROM tokens WHERE uid=? AND purpose IN ('bind','pair')", (u["id"],))
        c.execute("DELETE FROM wecom_cards WHERE uid=?", (u["id"],))
    return {"ok": True}


@collaboration.post("/api/admin/invite")
def issue(form: Login, u=Depends(admin)):
    if s.DEMO:
        raise ValueError("演示库不创建正式账号")
    with s.db() as c:
        return {"token": invite(c, form.name)}


@collaboration.post("/api/admin/remove/{uid}")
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
        if s.PERSONAL and code not in s.source_catalog(c):
            raise HTTPException(403, "个人版仅支持管理采集来源")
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
    if code:
        with s.db() as c:
            if code not in s.source_catalog(c):
                raise ValueError("来源无效")
    if editor.lock.locked():
        raise ValueError("正在同步，请稍候")
    tasks.add_task(editor.refresh, [code] if code else None)
    if s.PERSONAL:
        from labbrief.notifications.delivery import catch_up

        if not code:
            tasks.add_task(github_digest.refresh)
        tasks.add_task(catch_up)
    return {"ok": True}


@app.post("/api/admin/enrich")
def enrich(u=Depends(admin)):
    try:
        return {"count": editor.enrich()}
    except Exception as e:
        raise ValueError("模型未能完成本批次，已保留原始条目") from e


app.include_router(collaboration)
app.include_router(data_management.router, dependencies=[Depends(reading_owner)])
app.include_router(updates.router, dependencies=[Depends(reading_owner)])
app.include_router(backups.router, dependencies=[Depends(reading_owner)])
app.include_router(journal_subscriptions.router, dependencies=[Depends(reading_owner)])
app.include_router(weread.router, dependencies=[Depends(reading_owner)])
