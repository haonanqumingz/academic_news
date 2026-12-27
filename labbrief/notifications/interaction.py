"""Scope WeCom callbacks to the single paired lab and to an authenticated member."""

import os
import secrets

import labris
from labbrief import store as s


def room(c):
    return (
        os.getenv("LAB_WECOM_GROUP_ID")
        or c.execute("SELECT room FROM wecom_config WHERE id=1").fetchone()[0]
    )


def pair(c, who, chat, token):
    if room(c):
        return
    # A bystander copying this command cannot spend another admin's code.
    if c.execute(
        """DELETE FROM tokens WHERE purpose='pair' AND digest=? AND expires>?
        AND uid IN (SELECT id FROM users WHERE wecom=? AND active AND admin)""",
        (s.sha(token), int(s.now().timestamp()), who),
    ).rowcount:
        c.execute("UPDATE wecom_config SET room=? WHERE id=1", (chat,))
        c.execute("DELETE FROM tokens WHERE purpose='pair'")
        return "已关联课题组。成员请先私聊绑定，再 @我 发送「卡片 R编号」或「收录 AI 链接 标题」。"


def detach(c):
    if os.getenv("LAB_WECOM_GROUP_ID"):
        raise ValueError("本机固定了企微群，请由部署者修改配置")
    c.execute("UPDATE wecom_config SET room=NULL WHERE id=1")
    c.execute("DELETE FROM tokens WHERE purpose='pair'")
    c.execute("DELETE FROM wecom_cards WHERE uid=0")


def card(c, uid, target, doc):
    """uid=0 always uses public evidence, including when a private copy exists."""
    item = s.require_doc(c, uid, doc)
    now = int(s.now().timestamp())
    c.execute("DELETE FROM wecom_cards WHERE expires<=?", (now,))
    task = secrets.token_hex(16)
    c.execute(
        "INSERT INTO wecom_cards VALUES(?,?,?,?,?)", (task, doc, uid, s.sha(target), now + 7 * 86400)
    )
    code = item["code"]
    summary = (item.get("summary") or item.get("excerpt") or "").strip()
    result = {
        "card_type": "button_interaction",
        "task_id": task,
        "main_title": {
            "title": f"{code} · {(item.get('headline') or item['title'])[:80]}",
            "desc": (summary[:200] + "\n" if summary else "")
            + f"按钮有效 7 天，也可私聊发送「收藏 {code}」",
        },
        "button_list": [{"text": "收藏到研讯", "key": "save", "style": 1}],
    }
    url = labris.url(item["url"])
    if url:
        result["card_action"] = {"type": 1, "url": url}
    return result


def click(body):
    if s.DEMO or os.getenv("LAB_BOT") != "1":
        return
    who = body.get("from", {}).get("userid")
    mode = body.get("chattype")
    private = mode == "single"
    target = who if private else body.get("chatid")
    event = body.get("event", {})
    data = event.get("template_card_event") or event
    task = data.get("task_id")
    if (
        not who
        or not target
        or mode not in ("single", "group")
        or event.get("eventtype") != "template_card_event"
        or not task
        or data.get("event_key") != "save"
    ):
        return
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        if not s.enabled(c, "bot") or not s.enabled(c, "favorites"):
            return
        if not private and room(c) != target:
            return
        member = c.execute("SELECT id FROM users WHERE active AND wecom=?", (who,)).fetchone()
        if not member:
            return
        uid = member[0]
        scope = uid if private else 0
        row = c.execute(
            "SELECT doc FROM wecom_cards WHERE task=? AND uid=? AND target=? AND expires>?",
            (task, scope, s.sha(target), int(s.now().timestamp())),
        ).fetchone()
        if not row or not s.visible(c, scope, row[0]):
            return
        if not c.execute("INSERT OR IGNORE INTO wecom_clicks VALUES(?,?)", (task, uid)).rowcount:
            return
        doc = row[0]
        s.activity(c, uid, doc, "save")
        item = s.require_doc(c, scope, doc)
        receipt = {
            "card_type": "text_notice",
            "task_id": task,
            "main_title": {
                "title": f"{item['code']} · {item['title'][:80]}",
                "desc": "已收藏到研讯，可在个人收藏中查看或取消。",
            },
        }
        if labris.url(item["url"]):
            receipt["card_action"] = {"type": 1, "url": item["url"]}
        return receipt
