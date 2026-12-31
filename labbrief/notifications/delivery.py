"""Single-process scheduler. A claimed part is never replayed without a decision."""

import asyncio
import datetime as dt
import json
import logging
import os
from threading import Event

import mobile_push
from labbrief import editions, personal_backup, store as s
from labbrief.feeds import github_digest
from labbrief.recommendations import discovery, editor

log = logging.getLogger("uvicorn.error")
LIMIT = 3600  # conservative local budget including the prefix, in UTF-8 bytes


def _brief_header(topic, label, kind, date, items, continued=False, dedupe_note=""):
    suffix = "周报" if kind == "weekly" else "晨报"
    if continued:
        return f"**研讯 · {label}{suffix}（续）**  {date}"
    lines = [
        f"**研讯 · {label}{suffix}**  {date} · 共 {len(items)} 篇",
    ]
    if dedupe_note and kind != "weekly":
        lines.append(editor.mdtext(dedupe_note)[:160])
    if len(items) > 1:
        lines.append("")
        lines.append("今日要点" if kind != "weekly" else "本周要点")
        for idx, obj in enumerate(items[:8], 1):
            t = editor.mdtext(obj.get("headline") or obj["title"])[:40]
            lines.append(f"{idx}. {t}")
    lines.append("---")
    return "\n".join(lines)


def split(entries, kind, date, cards=False, dedupe_note="", rejected_notes=None):
    topic_order = [t for t in s.TOPICS if any(obj["topic"] == t for obj in entries)]
    for ti, topic in enumerate(topic_order):
        label = s.TOPICS[topic]
        topic_items = [obj for obj in entries if obj["topic"] == topic]
        if not topic_items:
            continue
        first_title = _brief_header(
            topic,
            label,
            kind,
            date,
            topic_items,
            continued=False,
            dedupe_note=dedupe_note if ti == 0 else "",
        )
        cont_title = _brief_header(topic, label, kind, date, topic_items, continued=True)
        title = first_title
        ids, body = [], title
        first = cards
        for idx, obj in enumerate(topic_items, 1):
            text = "\n\n" + editor.render(obj, kind == "weekly", index=idx)
            if len((cont_title + text).encode()) > LIMIT:
                # Avoid splitting a URL, a markdown link or a multi-byte character.
                text = text.split("\n[阅读原文](")[0]
                text = (
                    text.encode()[: LIMIT - len(cont_title.encode()) - 80].decode(errors="ignore")
                    + "\n… 详见网站 "
                    + obj["code"]
                )
            if ids and len((body + text).encode()) > LIMIT:
                yield topic, ids, body
                title = cont_title
                ids, body = [], title
            elif not ids and len((body + text).encode()) > LIMIT:
                title = cont_title
                body = title
            ids.append(obj["id"])
            body += text
            if first:
                yield topic, ids, body
                first = False
                title = cont_title
                ids, body = [], title
        if ids:
            if ti == len(topic_order) - 1 and rejected_notes and kind != "weekly":
                note_lines = ["\n\n---\n**取舍说明**"]
                for r in rejected_notes[:3]:
                    rt = editor.mdtext(r.get("title") or "")[:45]
                    rr = editor.mdtext(r.get("reason") or "")[:50]
                    if rt:
                        note_lines.append(f"- {rt}" + (f"：{rr}" if rr else ""))
                tail = "\n".join(note_lines)
                if len(note_lines) > 1 and len((body + tail).encode()) <= LIMIT:
                    body += tail
            yield topic, ids, body


def due(pref, kind, at):
    hhmm = at.strftime("%H:%M")
    if kind == "weekly":
        return pref["weekly"] and at.weekday() == pref["week_day"] and hhmm == pref["week_time"]
    return pref["daily"] and hhmm == pref["time"]


def allowed(c, uid, kind, at):
    if s.PERSONAL and uid != 1:
        return False
    if uid and not c.execute("SELECT 1 FROM users WHERE active AND id=?", (uid,)).fetchone():
        return False
    return (kind != "weekly" or s.enabled(c, "weekly")) and due(s.rules(c, uid), kind, at)


def plan(c, uid, kind, at, *, catchup=False):
    date = at.date().isoformat()
    if (
        not allowed(c, uid, kind, at)
        or editions.recorded(c, uid, date, kind)
        or c.execute(
            "SELECT 1 FROM deliveries WHERE uid=? AND period=? AND kind=?", (uid, date, kind)
        ).fetchone()
    ):
        return []
    pref = s.rules(c, uid)
    outbound = not catchup and external(c, uid)
    if kind == "weekly":
        items = editor.week(c, uid, at)["entries"]
    else:
        # A local edition is already read in the web channel, but should never
        # suppress the first real WeCom notification when that is enabled.
        # Personal selection already applies the same 21-day cooldown as the preview.
        omit = set() if outbound or s.PERSONAL else editions.included(c, uid)
        for row in c.execute(
            """SELECT ids FROM deliveries WHERE kind='daily' AND uid=?
            AND state IN ('accepted','uncertain','sending','covered')""",
            (uid,),
        ):
            omit.update(json.loads(row[0]))
        if uid and pref["skip_group"] and os.getenv("LAB_GROUP_SHARED") == "1":
            covered = set()
            for row in c.execute(
                """SELECT ids FROM deliveries WHERE kind='daily' AND uid=0
                AND period=? AND state='accepted'""",
                (date,),
            ):
                covered.update(json.loads(row[0]))
            covered -= omit
            if covered:
                c.execute(
                    "INSERT INTO deliveries VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        uid,
                        date,
                        kind,
                        0,
                        "群内已推送",
                        s.pack(sorted(covered)),
                        "个人晨报已跳过 " + ", ".join(f"R{i:04d}" for i in sorted(covered)),
                        "covered",
                        s.stamp(),
                        "",
                    ),
                )
                omit.update(covered)
        items = editor.selection(c, uid, pref, omit=omit, day=at.date())[0]
        if s.PERSONAL and not items:
            # No empty edition. A later paper sync may still populate the desktop,
            # while an opted-in GitHub update can use today's single mobile claim.
            if mobile_push.github_pending(c, date):
                mobile_push.queue_daily(c, date)
            return []
    cur = editor.get_curation(c, uid, date) if (uid and kind == "daily") else None
    dedupe_note = cur["dedupe_note"] if cur else ""
    rejected_notes = cur["rejected_notes"] if cur else []
    roaming_notes = cur.get("roaming_notes", []) if cur else []
    editions.record(
        c,
        uid,
        kind,
        at,
        items,
        "catchup" if catchup else "scheduled" if outbound else "web",
        dedupe_note=dedupe_note,
        rejected_notes=rejected_notes,
        roaming_notes=roaming_notes,
    )
    if kind == "daily" and items:
        editor.record_memory(c, uid, items, period=date)
        if s.PERSONAL and uid == 1 and (any(s.reading_paper(item) for item in items)
                                       or mobile_push.github_pending(c, date)):
            mobile_push.queue_daily(c, date)
    cards = bool(uid and kind == "daily" and pref["cards"] and outbound and s.enabled(c, "favorites"))
    parts = list(
        split(items, kind, date, cards, dedupe_note=dedupe_note, rejected_notes=rejected_notes)
    )
    seen = set()
    for n, (topic, ids, body) in enumerate(parts, 1):
        channel = (("私聊" if uid else "群聊") if outbound else "网页") + " · " + s.TOPICS[topic]
        if cards and topic not in seen:
            channel += " · 卡片"
            seen.add(topic)
        c.execute(
            "INSERT INTO deliveries VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                uid,
                date,
                kind,
                n,
                channel,
                s.pack(ids),
                body,
                "preview" if catchup else "queued",
                s.stamp(),
                "",
            ),
        )
    return parts


def external(c, uid):
    return s.can_deliver(c, uid)


async def add_analysis(uid, at, parts, snapshot):
    """Keep AI review opt-in, and never combine group routes in the same prompt."""
    if not parts or not snapshot.get("week_ai") or not editor.model_ready():
        return
    for topic in dict.fromkeys(p[0] for p in parts):
        with s.db() as c:
            if (
                not s.enabled(c, "summary")
                or not allowed(c, uid, "weekly", at)
                or s.rules(c, uid) != snapshot
                or not s.enabled(c, topic)
            ):
                return
            report = editor.week(c, uid, at)
            report["entries"] = [x for x in report["entries"] if x["topic"] == topic]
        if not report["entries"]:
            continue
        try:
            result = await asyncio.to_thread(editor.analyze_week, report)
        except Exception as exc:
            log.warning("Weekly analysis unavailable (%s)", type(exc).__name__)
            continue
        body = "研讯 · " + s.TOPICS[topic] + " · AI 周报归纳\n" + editor.mdtext(result)[:800]
        with s.db() as c:
            if not s.enabled(c, "summary") or s.rules(c, uid) != snapshot:
                return
            c.execute(
                "INSERT INTO deliveries VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    uid,
                    str(at.date()),
                    "weekly",
                    len(parts) + 1,
                    ("私聊" if uid else "群聊") + " · " + s.TOPICS[topic],
                    "[]",
                    body,
                    "queued",
                    s.stamp(),
                    "",
                ),
            )
        parts.append((topic, [], body))


async def deliver(uid, kind, at, transport):
    if uid and kind == "daily":
        from labbrief import llm

        cfg = llm.load_config(uid)
        if cfg and llm.configured(uid) and cfg.get("autoDaily", True):
            with s.db() as c:
                should_enrich = allowed(c, uid, kind, at) and not editions.recorded(
                    c, uid, at.date().isoformat(), kind
                )
            if should_enrich:
                try:
                    await asyncio.to_thread(editor.enrich_user, uid, 15)
                except Exception as exc:
                    log.warning("Personal daily enrich failed (%s)", type(exc).__name__)
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        parts = plan(c, uid, kind, at)
        authorized = external(c, uid)
        snapshot = s.rules(c, uid)
        cards = bool(uid and kind == "daily" and snapshot["cards"] and s.enabled(c, "favorites"))
        recipient = c.execute("SELECT wecom FROM users WHERE id=?", (uid,)).fetchone()[0] if uid else ""
    if kind == "weekly":
        await add_analysis(uid, at, parts, snapshot)
    seen = set()
    for part, (topic, ids, body) in enumerate(parts, 1):
        as_card = cards and topic not in seen
        seen.add(topic)
        key = (uid, at.date().isoformat(), kind, part)
        with s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            current = (
                c.execute("SELECT wecom FROM users WHERE id=?", (uid,)).fetchone()[0] if uid else ""
            )
            if (
                not allowed(c, uid, kind, at)
                or current != recipient
                or snapshot != s.rules(c, uid)
                or not s.enabled(c, topic)
                or (not ids and not s.enabled(c, "summary"))
            ):
                state = "cancelled"
            elif not external(c, uid) or not authorized:
                state = "preview"
            elif uid and (not current or not s.enabled(c, "bot") or os.getenv("LAB_BOT") != "1"):
                state = "unbound"
            else:
                state = "sending"
            if (
                not c.execute(
                    """UPDATE deliveries SET state=?,updated=?
                WHERE uid=? AND period=? AND kind=? AND part=? AND state='queued'""",
                    (state, s.stamp(), *key),
                ).rowcount
                or state != "sending"
            ):
                continue
        try:
            send = (
                transport(recipient, topic, body, card_doc=ids[0], owner=uid)
                if as_card
                else transport(recipient, topic, body)
            )
            state = await asyncio.wait_for(send, timeout=25)
            if state not in ("accepted", "unavailable", "rejected"):
                state = "uncertain"
        except Exception:
            state = "uncertain"
        with s.db() as c:
            c.execute(
                "UPDATE deliveries SET state=?,updated=? WHERE uid=? AND period=? AND kind=? AND part=?",
                (state, s.stamp(), *key),
            )
    if s.PERSONAL and uid == 1 and kind == "daily":
        await asyncio.to_thread(mobile_push.resume_pending, at)


async def tick(at, transport=None):
    if transport is None:
        from labbrief.notifications.wecom import send as transport
    if s.PERSONAL:
        await asyncio.to_thread(mobile_push.resume_pending, at)
    with s.db() as c:
        ids = [
            u[0]
            for u in c.execute(
                "SELECT id FROM users WHERE active AND (password IS NOT NULL OR ?)",
                (s.DEMO or s.PERSONAL,),
            )
        ]
        schedule = {i: s.rules(c, i) for i in (ids if s.PERSONAL else [0, *ids])}

    async def dispatch(uid, kind):
        try:
            await deliver(uid, kind, at, transport)
        except Exception as exc:
            log.warning("Digest %s %d interrupted (%s)", kind, uid, type(exc).__name__)

    for kind in ("daily", "weekly"):
        recipients = [i for i, p in schedule.items() if due(p, kind, at)]
        if not recipients:
            continue
        independent = [
            i for i in recipients if not i or kind != "daily" or not schedule[i]["skip_group"]
        ]
        await asyncio.gather(*(dispatch(i, kind) for i in independent))
        await asyncio.gather(*(dispatch(i, kind) for i in recipients if i not in independent))
    if s.PERSONAL:
        await asyncio.to_thread(mobile_push.auto_weekly, at)


def _start_github():
    detached = Event()

    def collect():
        try:
            github_digest.refresh()
            # After a late wake a slow, otherwise standalone GitHub update
            # must not wait for tomorrow. The normal schedule and claim still apply.
            if detached.is_set() and not editor.lock.locked():
                catch_up()
        except Exception as exc:
            log.warning("GitHub collection incomplete (%s)", type(exc).__name__)

    job = asyncio.get_running_loop().run_in_executor(None, collect)
    personal_backup.track(job)
    return job, detached


async def _wait_github(job):
    # A slow project feed can finish in the background without holding up papers.
    future, detached = job
    _, pending = await asyncio.wait({future}, timeout=2)
    if pending:
        detached.set()


async def refresh():
    github = _start_github() if s.PERSONAL else None
    try:
        if not await asyncio.to_thread(editor.refresh):
            return  # The active collection owns catch-up.
        await asyncio.to_thread(editor.enrich)
    except Exception as exc:
        log.warning("Collection incomplete (%s)", type(exc).__name__)
    if s.PERSONAL:
        # A failed optional analysis must not prevent a local daily edition.
        try:
            await _wait_github(github)
            await asyncio.to_thread(catch_up)
        except Exception as exc:
            log.warning("Personal catch-up interrupted (%s)", type(exc).__name__)


def _collection_window(at, time):
    """Today's issue, or tomorrow's once its pre-midnight collection starts."""
    day = dt.timedelta(days=1)
    scheduled = dt.datetime.combine(at.date(), dt.time.fromisoformat(time), tzinfo=at.tzinfo)
    if at >= scheduled + day - dt.timedelta(minutes=30):
        scheduled += day
    first = scheduled - dt.timedelta(minutes=30)
    retry = scheduled - dt.timedelta(minutes=10)
    late = scheduled + dt.timedelta(hours=1)
    if late.date() > at.date():
        late -= day
    # The primary sync may have been yesterday. A previous evening's
    # follow-up is only relevant if it actually crossed into today.
    slots = [first]
    if late.date() == at.date():
        slots.append(late)
    cutoff = max((slot for slot in slots if slot <= at), default=None)
    return scheduled, first, retry, cutoff


def retry_morning_sources(at):
    """One retry for active paper feeds that failed before the retry slot."""
    if not s.PERSONAL:
        return
    with s.db() as c:
        prefs = s.rules(c, 1)
        scheduled, first, retry, _ = _collection_window(at, prefs["time"])
        if not (prefs["daily"] and prefs["topics"]["paper"]["enabled"] and retry <= at < scheduled):
            return
        selected = s.collection_sources(c)
        failed = [
            code for (code,) in c.execute(
                "SELECT code FROM health WHERE error IS NOT NULL AND attempted>=? AND attempted<?",
                (first.strftime("%Y-%m-%dT%H:%M"), retry.strftime("%Y-%m-%dT%H:%M")),
            )
            if (code in selected and selected[code][1] == "paper" and selected[code][3] != "wechat")
            or (code == discovery.CODE and s.enabled(c, "openalex")
                and (prefs.get("track_citations") or prefs.get("find_similar")))
        ]
    if failed:
        editor.refresh(failed)


def catch_up(at=None):
    """Never replay missed WeCom sends. Personal mobile delivery is a separate opt-in."""
    if not s.DEMO and os.getenv("LAB_WEB_CATCHUP") != "1":
        return
    at = at or s.now()
    new_daily = False
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        ids = [r[0] for r in c.execute("SELECT id FROM users WHERE active")]
        for uid in (ids if s.PERSONAL else [0, *ids]):
            pref = s.rules(c, uid)
            for kind, field in (("daily", "time"), ("weekly", "week_time")):
                scheduled = dt.datetime.combine(
                    at.date(), dt.time.fromisoformat(pref[field]), tzinfo=at.tzinfo
                )
                if scheduled < at:
                    parts = plan(c, uid, kind, scheduled, catchup=True)
                    if s.PERSONAL and uid == 1 and kind == "daily" and parts:
                        new_daily = True
    if new_daily:
        mobile_push.auto_daily(at.date().isoformat())
    elif s.PERSONAL:
        mobile_push.resume_pending(at)
    if s.PERSONAL:
        mobile_push.auto_weekly(at)


async def resume_demo(at):
    if not s.DEMO and os.getenv("LAB_WEB_CATCHUP") != "1":
        return
    # On a cold start after the morning collection window, try the public
    # sources first. Reopening an already refreshed app shouldn't fetch again.
    with s.db() as c:
        selected = s.collection_sources(c)
        stamps = dict(c.execute("SELECT code,attempted FROM health"))
        prefs = s.rules(c, 1) if s.PERSONAL else None
        scheduled, first, _, slot = _collection_window(at, prefs["time"] if prefs else "08:00")
        awaiting_daily = (s.PERSONAL and at >= first and prefs["daily"]
                          and not editions.recorded(c, 1, scheduled.date().isoformat(), "daily"))
    cutoff = slot.strftime("%Y-%m-%dT%H:%M") if slot else None
    behind = cutoff and any((stamps.get(code) or "") < cutoff for code in selected)
    # A new personal installation starts offline until the user syncs or a scheduled slot arrives.
    if behind and (not s.PERSONAL or stamps or at == slot or any(v[1] == "paper" for v in selected.values())):
        await refresh()
    elif s.PERSONAL:
        # A shutdown after the journal collection can leave just the
        # subscribed feeds behind. Refresh those before planning the issue.
        if awaiting_daily and not editor.lock.locked():
            from labbrief.feeds import wxfeeds

            github = _start_github()
            await asyncio.to_thread(wxfeeds.refresh_all, since=cutoff)
            await _wait_github(github)
        elif at.time() >= dt.time(7, 30):
            await _wait_github(_start_github())
        await asyncio.to_thread(retry_morning_sources, at)
    await asyncio.to_thread(catch_up, at)
    await tick(at)


async def _scheduled_tick(at, collection):
    # A slow morning sync or a late wake may overlap the delivery minute.
    if collection and not collection.done():
        await asyncio.wait({collection}, timeout=120)
    await tick(at)


async def _zotero_tick():
    from labbrief.zotero import subscriptions
    try:
        await asyncio.to_thread(subscriptions.refresh_due)
    except Exception as exc:
        log.warning("Local Zotero refresh interrupted (%s)", type(exc).__name__)


async def _library_tick():
    try:
        await asyncio.to_thread(mobile_push.auto_library)
    except Exception as exc:
        log.warning("Library guide interrupted (%s)", type(exc).__name__)


async def worker():
    with s.db() as c:
        c.execute("UPDATE deliveries SET state='uncertain' WHERE state='sending'")
        c.execute("UPDATE deliveries SET state='cancelled' WHERE state='queued'")
    last = None
    jobs = set()
    collection = None
    try:
        while True:
            if s.PERSONAL and personal_backup.restoring:
                await asyncio.sleep(0.25)
                continue
            at = s.now().replace(second=0, microsecond=0)
            if at != last:
                missed = last is None or at - last > dt.timedelta(minutes=1)
                last = at
                if missed and (s.DEMO or os.getenv("LAB_WEB_CATCHUP") == "1"):
                    work = [asyncio.create_task(resume_demo(at))]
                    if s.PERSONAL:
                        collection = work[0]
                else:
                    work = []
                    time = "08:00"
                    if s.PERSONAL:
                        with s.db() as c:
                            time = s.rules(c, 1)["time"]
                    _, _, retry, slot = _collection_window(at, time)
                    if at == slot:
                        collection = asyncio.create_task(refresh())
                        work.append(collection)
                    elif s.PERSONAL and at.time() == dt.time(7, 30):
                        _start_github()
                    elif s.PERSONAL and at == retry:
                        collection = asyncio.create_task(asyncio.to_thread(retry_morning_sources, at))
                        work.append(collection)
                    work.append(asyncio.create_task(_scheduled_tick(at, collection if s.PERSONAL else None)))
                if s.PERSONAL:
                    if missed or at.minute % 30 == 0:
                        work.append(asyncio.create_task(_zotero_tick()))
                    work.append(asyncio.create_task(_library_tick()))
                for job in work:
                    jobs.add(job)
                    if s.PERSONAL:
                        personal_backup.track(job)
                    job.add_done_callback(jobs.discard)
            await asyncio.sleep(5)
    finally:
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
