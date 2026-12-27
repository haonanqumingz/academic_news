"""Offline simulation of SDK events and authenticated dashboard requests."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

import server
from labbrief import store as s
from labbrief.notifications import delivery, interaction, wecom
from labbrief.recommendations import editor


def frame(who="u1", group="room", text="", task=None, nested=True):
    event = {"task_id": task, "event_key": "save"}
    return {
        "msgid": s.sha(str((who, group, text, task))),
        "from": {"userid": who},
        "chatid": group,
        "chattype": "group" if group else "single",
        "msgtype": "event" if task else "text",
        "text": {"content": text},
        "event": {
            "eventtype": "template_card_event",
            **({"template_card_event": event} if nested else event),
        },
    }


class Interaction(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)
        for scope in [
            patch.dict(
                os.environ,
                {
                    "LAB_BOT": "1",
                    "LAB_SEND": "0",
                    "LAB_LOCAL_SETUP": "1",
                    "WECOM_BOT_ID": "",
                    "WECOM_BOT_SECRET": "",
                    "LAB_WECOM_GROUP_ID": "",
                    "LAB_SEND_GROUP": "0",
                },
            ),
            patch.multiple(s, DATA=path, DB=path / "team.sqlite3", DEMO=False),
            patch.multiple(
                wecom, client=AsyncMock(), _state="connecting", _local=("local-id", "local-secret")
            ),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
        ]:
            scope.start()
            self.addCleanup(scope.stop)
        s.init()
        with s.db() as c:
            c.execute("UPDATE switches SET enabled=1 WHERE code='bot'")
            for n in (1, 2):
                c.execute(
                    "INSERT INTO users(name,admin,wecom,password) VALUES(?,?,?,?)",
                    (str(n), n == 1, "u" + str(n), "fake"),
                )
            self.admin = dict(id=1, admin=True, bound=True)
            self.doc = s.put(
                c, dict(title="public", topic="ai", type="ai", url="https://example.org/a"), 0, "public"
            )
            s.put(
                c,
                dict(
                    title="private",
                    topic="ai",
                    type="ai",
                    url="https://example.org/a",
                    excerpt="private note",
                ),
                1,
                "personal",
            )
            self.hidden = s.put(
                c,
                dict(title="secret", topic="ai", type="ai", url="https://example.org/b"),
                1,
                "personal",
            )

    def pair(self):
        text = "@研讯 关联群 " + server.pair_group(self.admin)["token"]
        self.assertIsNone(wecom.command(frame("u2", "wrong", text)))
        self.assertIn("已关联", wecom.command(frame(text=text)))
        self.assertIsNone(wecom.command(frame(group="other", text=text)))
        return text

    def test_group_and_two_people(self):
        text = self.pair()
        self.assertIsNone(wecom.command(frame(text="卡片 R0002")))
        self.assertIsNone(wecom.command(frame(group="wrong", text="卡片 R0001")))
        card = wecom.command(frame(text="卡片 R0001"))
        self.assertNotIn("private", s.pack(card))
        task = card["task_id"]
        self.assertIsNone(interaction.click(frame(group="wrong", task=task)))
        self.assertIsNone(interaction.click(frame(group="", task=task)))
        for who in ("u1", "u2"):
            self.assertEqual(
                interaction.click(frame(who, task=task, nested=who == "u2"))["task_id"], task
            )
            self.assertIn("R0001", wecom.command(frame(who, "", "我的收藏")))
        with s.db() as c:
            self.assertFalse(editor.week(c, 0)["entries"])
            s.activity(c, 1, self.doc, "unsave")
        self.assertIsNone(interaction.click(frame(task=task)))
        with s.db() as c:
            self.assertNotIn("save", s.require_doc(c, 1, self.doc)["activity"])
            self.assertIn("save", s.require_doc(c, 2, self.doc)["activity"])
        server.detach_group(self.admin)
        self.assertIsNone(wecom.command(frame(text=text)))
        with s.db() as c:
            self.assertFalse(interaction.room(c))
            self.assertFalse(c.execute("SELECT 1 FROM wecom_cards").fetchone())

    def test_private_card_expiry_unbind_and_switches(self):
        self.pair()
        task = wecom.command(frame(group="", text="卡片 R0002"))["task_id"]
        self.assertIsNone(interaction.click(frame("u2", "", task=task)))
        self.assertIsNone(interaction.click(frame(task=task)))
        with s.db() as c:
            c.execute("UPDATE switches SET enabled=0 WHERE code='favorites'")
        self.assertIsNone(interaction.click(frame(group="", task=task)))
        with s.db() as c:
            c.execute("UPDATE switches SET enabled=1 WHERE code='favorites'")
            c.execute("UPDATE wecom_cards SET expires=0")
        self.assertIsNone(interaction.click(frame(group="", task=task)))
        with s.db() as c:
            second = interaction.card(c, 1, "u1", 2)
        server.unbind(self.admin)
        self.assertIsNone(interaction.click(frame(group="", task=second["task_id"])))
        with s.db() as c:
            self.assertFalse(c.execute("SELECT 1 FROM activities").fetchone())

    def test_sdk_dispatch_without_connecting(self):
        try:
            import aibot
        except ImportError:
            self.skipTest("optional SDK")

        async def run():
            self.pair()
            bot = aibot.WSClient(
                aibot.WSClientOptions(bot_id="local-id", secret="local-secret", logger=wecom.QuietSDK())
            )
            bot.reply_template_card = AsyncMock()
            bot.update_template_card = AsyncMock()
            wecom.attach(bot, wecom.credentials())
            bot.emit("authenticated")
            bot._ws_manager.on_message(
                {
                    "cmd": "aibot_msg_callback",
                    "body": frame(text="收录 AI https://example.org/new 新功能"),
                }
            )
            await bot.wait_for_complete()
            card = bot.reply_template_card.await_args.args[1]
            body = frame("u2", task=card["task_id"])
            bot._ws_manager.on_message({"cmd": "aibot_event_callback", "body": body})
            await bot.wait_for_complete()
            self.assertEqual(bot.update_template_card.await_args.kwargs["userids"], ["u2"])
            self.assertIn("已收藏", s.pack(bot.update_template_card.await_args.args[1]))
            with s.db() as c:
                self.assertEqual(len(editor.week(c, 2)["entries"]), 1)
                with self.assertRaises(ValueError):
                    wecom.check_identity(c, "other")

        asyncio.run(run())

    def test_delivery_opt_in(self):
        self.pair()
        with s.db() as c:
            c.execute("UPDATE switches SET enabled=1 WHERE code='delivery'")
            prefs = s.rules(c, 1)
            prefs["cards"] = True
            s.save_rules(c, 1, prefs)
        at = s.now().replace(hour=8, minute=0, second=0, microsecond=0)
        bot = wecom.client
        bot.send_message.return_value = {"errcode": 0}
        self.assertEqual(asyncio.run(wecom.send("u1", "ai", "test")), "unavailable")
        bot.send_message.assert_not_called()
        os.environ["LAB_SEND"] = "1"
        asyncio.run(delivery.deliver(1, "daily", at, wecom.send))
        calls = bot.send_message.await_args_list
        self.assertTrue(calls)
        self.assertEqual(calls[0].args[0], "u1")
        self.assertEqual(calls[0].args[1]["msgtype"], "template_card")
        self.assertTrue(all(x.args[1]["msgtype"] == "markdown" for x in calls[1:]))
        self.assertEqual(asyncio.run(wecom.send("u2", "ai", "test", card_doc=2, owner=1)), "unavailable")
        os.environ["LAB_SEND_GROUP"] = "1"
        self.assertEqual(asyncio.run(wecom.send("", "ai", "group")), "accepted")
        self.assertEqual(bot.send_message.await_args.args[0], "room")

    def test_local_setup_admin_only_and_redaction(self):
        wecom.client = wecom._local = None
        with s.db() as c:
            tokens = [s.temp_token(c, n, "session", 600) for n in (1, 2)]

        async def run():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=server.app),
                base_url="http://127.0.0.1",
                headers={"X-Lab": "1"},
            ) as http:
                path = "/api/admin/connect"
                values = {"bot": "local-id", "secret": "local-secret"}
                http.cookies.set(server.COOKIE, tokens[1])
                self.assertEqual((await http.post(path, json=values)).status_code, 403)
                http.cookies.set(server.COOKIE, tokens[0])
                self.assertEqual((await http.post(path, json=values)).status_code, 200)
                resp = await http.get("/api/dashboard")
                self.assertEqual(resp.json()["wecom"]["state"], "connecting")
                self.assertNotIn("local-secret", resp.text)
                self.assertNotIn("local-id", resp.text)
                self.assertEqual((await http.post("/api/bind")).status_code, 400)
                with patch.dict(os.environ, LAB_LOCAL_SETUP="0"):
                    self.assertEqual((await http.post(path, json=values)).status_code, 403)

        asyncio.run(run())
