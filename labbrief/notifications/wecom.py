"""Opt-in WeCom adapters. No CLI login or credentials are read from local profiles."""

import asyncio
import json
import logging
import os
import re
import sqlite3

import requests

import labris
from labbrief import store as s
from labbrief.notifications import interaction
from labbrief.recommendations import editor

client = None
_local = None
_state = "connecting"
log = logging.getLogger("uvicorn.error")


def _cred_path():
    return s.DATA / "wecom" / "bot.json"


def _load_local():
    global _local
    if _local:
        return _local
    p = _cred_path()
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        bot = str(data.get("bot") or "").strip()
        secret = str(data.get("secret") or "").strip()
        if bot and secret:
            _local = (bot, secret)
            return _local
    except Exception:
        pass
    return None


def _save_local(bot, secret):
    p = _cred_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"bot": bot, "secret": secret}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def credentials():
    if os.getenv("WECOM_BOT_ID") and os.getenv("WECOM_BOT_SECRET"):
        return os.environ["WECOM_BOT_ID"], os.environ["WECOM_BOT_SECRET"]
    return _load_local()


def status(c):
    state = _state
    if s.DEMO or os.getenv("LAB_BOT") != "1":
        state = "disabled"
    elif not credentials():
        state = "missing"
    elif not s.enabled(c, "bot"):
        state = "off"
    elif client is not None:
        state = "online"
    return dict(
        state=state, paired=bool(interaction.room(c)), fixed=bool(os.getenv("LAB_WECOM_GROUP_ID"))
    )


def configure(c, bot, secret):
    global _local, _state
    if status(c)["state"] in ("disabled", "online") or os.getenv("WECOM_BOT_ID"):
        raise ValueError("请先停用当前连接，或检查主机配置")
    check_identity(c, bot)
    _local = (bot, secret)
    _save_local(bot, secret)
    _state = "connecting"
    c.execute("UPDATE switches SET enabled=1 WHERE code='bot'")


def check_identity(c, bot):
    identity = c.execute("SELECT identity FROM wecom_config WHERE id=1").fetchone()[0]
    if identity and identity != s.sha(bot):
        raise ValueError("该库已关联另一台机器人，请使用原 Bot ID")


class QuietSDK:
    # The SDK's default debug logger prints incoming message bodies, including bind tokens.
    def debug(self, *_args):
        pass

    info = warn = error = debug


def command(body):
    """Process trusted SDK events only. No public HTTP event endpoint."""
    if s.DEMO or os.getenv("LAB_BOT") != "1":
        return
    who = body.get("from", {}).get("userid")
    event = body.get("msgid")
    private = body.get("chattype") == "single"
    chat = body.get("chatid")
    if not who or not event or not private and (body.get("chattype") != "group" or not chat):
        return
    text = body.get("text", {}).get("content", "").strip()
    if not private:
        text = re.sub(r"^@\S+\s+", "", text)
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if not s.enabled(c, "bot"):
            return
        if not private and text.startswith("关联群 "):
            return interaction.pair(c, who, chat, text[4:].strip())
        if not private and chat != interaction.room(c):
            return
        if not c.execute(
            "INSERT OR IGNORE INTO inbound VALUES(?,?)", (s.sha(str(event)), s.stamp())
        ).rowcount:
            return
        if text.startswith("绑定 ") and private:
            try:
                uid = s.consume(c, text[3:].strip(), "bind")
                if c.execute(
                    "UPDATE users SET wecom=? WHERE id=? AND active AND wecom IS NULL", (who, uid)
                ).rowcount:
                    return "已绑定研讯。发送「帮助」查看指令，或「我的收藏」查看已收藏的条目。"
            except (ValueError, sqlite3.IntegrityError):
                pass
            return "绑定失败，请确认账号尚未绑定并重新获取绑定码。"
        user = c.execute("SELECT id FROM users WHERE wecom=? AND active", (who,)).fetchone()
        if not user:
            if private:
                return "请在研讯网站的账号菜单中生成绑定码，按提示私聊发送。"
            return
        uid = user[0]
        if text == "帮助":
            return (
                "按今日晨报序号操作：\n收藏 1  或  收藏 1 3\n取消收藏 1\n详情 1（获取解读与收藏卡片）\n"
                "也支持按条目编号：卡片 R0001 / 收藏 R0001 / 取消收藏 R0001\n"
                "收录 论文/AI 链接 标题（群内收录向全组公开，私聊收录仅本人可见）\n"
                "仅限私聊发送「我的收藏」「我的周报」「退订」「订阅晨报」。"
            )
        if private and text == "我的收藏" and s.enabled(c, "favorites"):
            saved = sorted(
                (x for x in s.visible(c, uid).values() if "save" in x["activity"]),
                key=lambda x: x["activity"]["save"],
                reverse=True,
            )
            return f"已收藏 {len(saved)} 条，最近收藏\n" + "\n".join(
                x["code"] + " " + editor.mdtext(x["title"])[:52] for x in saved[:10]
            )
        if private and text in ("退订", "订阅晨报"):
            p = s.rules(c, uid)
            p["daily"] = text != "退订"
            if text == "退订":
                p["weekly"] = False
            s.save_rules(c, uid, p)
            return "已停止个人推送。" if text == "退订" else "已订阅晨报，时间为 " + p["time"]
        if private and text == "我的周报" and s.enabled(c, "weekly"):
            report = editor.week(c, uid)
            rows = [x["code"] + " " + editor.mdtext(x["title"])[:52] for x in report["entries"][:10]]
            return f"近七天共 {len(report['entries'])} 条，完整周报请登录网站查看。\n" + "\n".join(rows)
        action = re.fullmatch(r"(卡片|收藏|取消收藏)\s*[Rr](\d{1,12})", text)
        if action:
            doc = int(action[2])
            scope = uid if private else 0
            if not s.enabled(c, "favorites") or not s.visible(c, scope, doc):
                return "条目不可见或收藏未开启。" if private else None
            if action[1] == "卡片":
                return interaction.card(c, scope, who if private else chat, doc)
            s.activity(c, uid, doc, "save" if action[1] == "收藏" else "unsave")
            return "已" + action[1] + f" R{doc:04d}" if private else None
        idx_detail = re.fullmatch(r"(?:详情|看|卡片)\s*(\d{1,2})", text)
        idx_save = re.fullmatch(r"(收藏|取消收藏)\s+([\d\s,，、]+)", text)
        if idx_detail or idx_save:
            from labbrief import editions

            scope = uid if private else 0
            cur = editions.latest_daily(c, scope)
            brief_ids = (
                [e["id"] for e in cur["entries"]]
                if cur and cur.get("entries")
                else [x["id"] for x in editor.selection(c, scope)[0]]
            )
            if idx_detail:
                n = int(idx_detail[1])
                if not (1 <= n <= len(brief_ids)):
                    return f"本期共 {len(brief_ids)} 篇，请输入 1–{len(brief_ids)} 的序号。" if private else None
                doc = brief_ids[n - 1]
                if not s.enabled(c, "favorites") or not s.visible(c, scope, doc):
                    return "条目不可见或收藏未开启。" if private else None
                return interaction.card(c, scope, who if private else chat, doc)
            if not s.enabled(c, "favorites"):
                return "收藏未开启。" if private else None
            verb = idx_save[1]
            nums = list(dict.fromkeys(int(x) for x in re.findall(r"\d+", idx_save[2])))
            done = []
            for n in nums[:10]:
                if 1 <= n <= len(brief_ids):
                    doc = brief_ids[n - 1]
                    if s.visible(c, scope, doc):
                        s.activity(c, uid, doc, "save" if verb == "收藏" else "unsave")
                        done.append((n, doc))
            if not done:
                return f"未找到对应序号（本期共 {len(brief_ids)} 篇）。" if private else None
            if private:
                idx_str = "、".join(str(n) for n, _ in done)
                code_str = "、".join(f"R{d:04d}" for _, d in done)
                return f"已{verb}第 {idx_str} 篇（{code_str}）"
            return None
        post = re.fullmatch(r"收录\s+(论文|AI)\s+(\S+)(?:\s+(.+))?", text, re.S)
        if not post or not s.enabled(c, "manual"):
            return
        topic = {"论文": "paper", "AI": "ai"}[post[1]]
        if not s.enabled(c, topic):
            return
        link = labris.url(post[2])
        if not link:
            return
        ds = (
            labris.dois(link)
            if re.match(r"^https?://(?:dx\.)?doi\.org/", link) and topic == "paper"
            else []
        )
        doi = ds[0] if len(ds) == 1 else ""
        item = dict(
            topic=topic,
            type="clue" if topic == "paper" and not doi else topic,
            url=link,
            title=post[3] or doi or link,
            doi=doi,
            source="个人收录" if private else "组内分享",
        )
        doc = s.put(c, item, uid if private else 0, "bot:" + str(uid))
        if not private:
            s.activity(c, uid, doc, "share")
        if s.enabled(c, "favorites"):
            return interaction.card(c, uid if private else 0, who if private else chat, doc)
        return ("私人收录" if private else "课题组已收录") + f" R{doc:04d}"


def attach(bot, identity):
    from aibot import generate_req_id

    @bot.on("authenticated")
    def ready():
        global client, _state
        if credentials() != identity:
            return
        with s.db() as c:
            if not s.enabled(c, "bot"):
                return
            check_identity(c, identity[0])
            c.execute("UPDATE wecom_config SET identity=? WHERE id=1", (s.sha(identity[0]),))
        client = bot
        _state = "connecting"

    @bot.on("disconnected")
    def down(*args):
        global client, _state
        if client is bot:
            client = None
            _state = "reconnecting"

    @bot.on("error")
    def error(exc):
        global _state, client
        if str(exc).startswith(("Authentication failed", "Max reconnect attempts exceeded")):
            _state = "failed"
            client = None
        elif _state != "failed":
            _state = "reconnecting"
        log.warning("WeCom connection error")

    @bot.on("message.text")
    async def message(frame):
        if client is not bot:
            return
        try:
            result = await asyncio.to_thread(command, frame.get("body", {}))
            if isinstance(result, dict):
                await bot.reply_template_card(frame, result)
            elif result:
                await bot.reply_stream(frame, generate_req_id("stream"), result, True)
        except Exception as exc:
            log.warning("Bot event failed (%s)", type(exc).__name__)

    @bot.on("event.template_card_event")
    async def on_card(frame):
        if client is not bot:
            return
        try:
            body = frame["body"]
            result = await asyncio.to_thread(interaction.click, body)
            if result:
                await bot.update_template_card(frame, result, userids=[body["from"]["userid"]])
        except Exception as exc:
            log.warning("Bot card update failed (%s)", type(exc).__name__)


async def listen():
    global client, _state
    if s.DEMO or os.getenv("LAB_BOT") != "1":
        return
    bot = active = None
    try:
        while True:
            with s.db() as c:
                pair = credentials() if s.enabled(c, "bot") else None
                if pair:
                    try:
                        check_identity(c, pair[0])
                    except ValueError:
                        _state = "mismatch"
                        pair = None
            retry = bool(pair and not bot and _state == "connecting")
            if active != pair or _state == "failed" or retry:
                if bot:
                    client = None
                    bot.disconnect()
                    bot = None
                if active != pair or retry:
                    active = pair
                    if pair:
                        _state = "connecting"
                        try:
                            from aibot import WSClient, WSClientOptions

                            bot = WSClient(
                                WSClientOptions(bot_id=pair[0], secret=pair[1], logger=QuietSDK())
                            )
                            attach(bot, pair)
                            await bot.connect()
                        except ImportError:
                            _state = "sdk"
                        except Exception as exc:
                            _state = "failed"
                            log.warning("WeCom connection failed (%s)", type(exc).__name__)
            await asyncio.sleep(1)
    finally:
        client = None
        if bot:
            bot.disconnect()


def webhook(endpoint, payload):
    response = requests.post(endpoint, json=payload, timeout=(5, 12), allow_redirects=False)
    response.raise_for_status()
    return response.json()


async def send(recipient, topic, body, *, card_doc=None, owner=None):
    if s.DEMO or os.getenv("LAB_SEND") != "1":
        return "unavailable"
    payload = {"msgtype": "markdown", "markdown": {"content": body}}
    with s.db() as c:
        if not s.enabled(c, "delivery") or not s.enabled(c, topic):
            return "unavailable"
        target = (
            c.execute("SELECT id FROM users WHERE active AND wecom=?", (recipient,)).fetchone()
            if recipient
            else (0,)
        )
        if not target or not s.can_deliver(c, target[0]):
            return "unavailable"
        if recipient and (
            not s.enabled(c, "bot")
            or not c.execute("SELECT 1 FROM users WHERE active AND wecom=?", (recipient,)).fetchone()
        ):
            return "unavailable"
        if card_doc is not None:
            if (
                not recipient
                or not owner
                or not s.enabled(c, "favorites")
                or not c.execute(
                    "SELECT 1 FROM users WHERE id=? AND active AND wecom=?", (owner, recipient)
                ).fetchone()
            ):
                return "unavailable"
            payload = {
                "msgtype": "template_card",
                "template_card": interaction.card(c, owner, recipient, card_doc),
            }
        if not recipient and os.getenv("LAB_SEND_GROUP") == "1":
            recipient = interaction.room(c)
            if not recipient or not s.enabled(c, "bot"):
                return "unavailable"
    if recipient:
        if client is None:
            return "unavailable"
        try:
            result = await client.send_message(recipient, payload)
        except RuntimeError as exc:
            if re.match(r"Reply ack error: errcode=-?\d+,", str(exc)):
                return "rejected"
            raise
    else:
        endpoint = os.getenv("WECOM_GROUP_" + topic.upper()) or os.getenv("WECOM_GROUP_DEFAULT", "")
        if not re.fullmatch(
            r"https://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?key=[\w-]+", endpoint
        ):
            return "unavailable"
        result = await asyncio.to_thread(webhook, endpoint, payload)
    if result.get("errcode") is None:
        return "uncertain"
    return "accepted" if result["errcode"] == 0 else "rejected"
