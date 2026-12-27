"""Offline regression tests. No network, live bot, real database or API keys."""

import asyncio
import datetime as dt
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

import labris
import manage
import server
from labbrief import editions, store as s
from labbrief.feeds import sources
from labbrief.notifications import delivery, wecom
from labbrief.recommendations import editor


class Lab(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        for scope in [
            patch.dict(os.environ, {"LAB_SEND": "0", "LAB_BOT": "0", "LAB_JOBS": "0", "LAB_MODEL": ""}),
            patch.multiple(s, DATA=self.home, DB=self.home / "demo.sqlite3", DEMO=True),
            patch("requests.sessions.Session.request", side_effect=AssertionError("network disabled")),
        ]:
            scope.start()
            self.addCleanup(scope.stop)
        s.init()
        self.at = s.now().replace(hour=8, minute=0, second=0, microsecond=0)

    def test_stdlib_ris(self):
        body = subprocess.check_output(
            [
                sys.executable,
                "-I",
                "-S",
                str(s.ROOT / "labris.py"),
                str(s.ROOT / "examples" / "sample.ris"),
            ],
            cwd=self.home,
        )
        a, b = labris.decode(body.decode().splitlines())
        self.assertEqual(b["doi"], "10.1016/s1872-2067(26)65292-8")
        self.assertEqual(labris.dois(b["doi"] + "催化"), [b["doi"]])
        with self.assertRaisesRegex(ValueError, "2"):
            list(labris.decode([labris.encode(a), labris.encode({}, "report")]))
        with self.assertRaises(ValueError):
            list(labris.parse("TY  - JOUR\nTI  - broken"))
        self.assertEqual(labris.url("javascript:alert(1)"), "")

    def test_same_paper_and_two_clues(self):
        a = next(labris.parse((s.ROOT / "examples" / "sample.ris").read_text("utf-8")))
        with s.db() as c:
            self.assertEqual(s.put(c, dict(a, excerpt="private-1"), 1, "ris"), 1)
            self.assertEqual(s.put(c, dict(a, source="组内分享"), 0, "manual:1"), 1)
            for n in (1, 2):
                xml = f"<rss><item><title>报道{n} {a['doi']}中文</title><link>https://example.org/{n}</link></item></rss>"
                row = next(sources.rss(xml.encode(), "材料人", "paper", "wechat"))
                self.assertEqual(row["candidates"], [a["doi"]])
                clue = s.put(c, row, 0, "wxmat")
                self.assertFalse(s.visible(c, 1)[1]["links"])
                c.execute("INSERT OR IGNORE INTO links VALUES(?,?,?)", (clue, 1, 2))
            self.assertEqual(len(s.visible(c, 2)[1]["links"]), 2)
            self.assertNotIn("RIS", s.visible(c, 2)[1]["sources"])
            self.assertIn("RIS", s.visible(c, 1)[1]["sources"])
            self.assertNotIn("private-1", s.pack(s.visible(c, 0)))
            self.assertFalse(any(x["type"] == "clue" for x in editor.selection(c, 1)[0]))

    def test_evidence_summary_scope(self):
        with s.db() as c:
            new = dict(
                title="Shared paper",
                type="paper",
                doi="10.1234/test",
                excerpt="unpublished",
                source="RIS",
            )
            doc = s.put(c, new, 1, "ris")
            c.execute("UPDATE switches SET enabled=1 WHERE code='summary'")
            c.execute(
                "INSERT INTO summaries VALUES(1,?,?)",
                (s.fingerprint(s.require_doc(c, 1, doc)), "confidential"),
            )
            self.assertNotIn(doc, s.visible(c, 2))
            self.assertEqual(s.require_doc(c, 1, doc)["summary"], "confidential")
            s.share(c, 1, doc)
            s.activity(c, 2, doc, "save")
            self.assertEqual(s.require_doc(c, 2, doc)["excerpt"], "")
            self.assertNotIn("confidential", s.pack(editor.week(c, 0)))
            self.assertEqual(editor.week(c, 0)["entries"][0]["actions"], ["海洋 分享"])
            self.assertEqual(editor.week(c, 2)["entries"][0]["actions"], ["收藏"])
            s.activity(c, 2, doc, "unsave")
            self.assertFalse(editor.week(c, 2)["entries"])

    def test_independent_settings(self):
        with s.db() as c:
            self.assertNotEqual(s.rules(c, 1), s.rules(c, 0))
            self.assertNotIn("ai", {i["topic"] for i in editor.selection(c, 2)[0]})
            p = s.rules(c, 1)
            p["topics"]["paper"].update(any=["DFT"], must=["DFT"], exclude=["DFT"])
            with self.assertRaises(ValueError):
                server.Rules(**p).checked()
            self.assertFalse(editor.contains("MD", "cmd.exe"))
            self.assertTrue(editor.contains("DFT", "dft-based"))
            self.assertTrue(all(s.rules(c, k)["daily"] for k in (0, 2)))
            p["daily"] = False
            s.save_rules(c, 1, p)
            self.assertFalse(delivery.allowed(c, 1, "daily", self.at))
            self.assertTrue(delivery.allowed(c, 2, "daily", self.at))

    def test_one_source_times_out(self):
        def read(k):
            if k == "hf":
                raise TimeoutError()
            return [dict(title="A new story", type="ai", url="https://example.net", source="OpenAI")]

        with patch("labbrief.recommendations.editor.read_source", read):
            editor.refresh(["hf", "openai"])
        with s.db() as c:
            self.assertEqual(
                dict(c.execute("SELECT code,error FROM health")), {"hf": "TimeoutError", "openai": None}
            )
            self.assertTrue(any(x["title"] == "A new story" for x in s.visible(c, 0).values()))

    def test_preview_no_network(self):
        transport = AsyncMock()
        asyncio.run(delivery.tick(self.at, transport))
        transport.assert_not_called()
        with s.db() as c:
            self.assertEqual(
                set(c.execute("SELECT DISTINCT state FROM deliveries").fetchone()), {"preview"}
            )
            self.assertEqual({r[0] for r in c.execute("SELECT uid FROM deliveries")}, {0, 1, 2})

    def test_daily_web_archive(self):
        late = self.at + dt.timedelta(hours=2)
        today = self.at.date().isoformat()
        delivery.catch_up(late)
        delivery.catch_up(late)
        with s.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM editions").fetchone()[0], 3)
            report = editions.read(c, 1, today, "daily")
            self.assertEqual(report["mode"], "catchup")
            self.assertTrue(report["problems"])
            self.assertNotIn("ai", {x["topic"] for x in editions.read(c, 2, today, "daily")["entries"]})
            first = {x["id"] for x in report["entries"]}
            original = next(x for x in report["entries"] if x["id"] == 1)
            c.execute("UPDATE evidence SET payload=json_set(payload,'$.title','different') WHERE doc=1")
            self.assertEqual(
                original, next(x for x in editions.read(c, 1, today, "daily")["entries"] if x["id"] == 1)
            )
            new = s.put(c, dict(type="ai", title="Added later", source="local"), 0, "sample")
        next_day = late + dt.timedelta(days=1)
        delivery.catch_up(next_day)
        with s.db() as c:
            entries = editions.read(c, 1, str(next_day.date()), "daily")["entries"]
            self.assertIn(new, {x["id"] for x in entries})
            self.assertFalse(first.intersection(x["id"] for x in entries))
            c.execute("UPDATE switches SET enabled=0 WHERE code='paper'")
            self.assertGreater(editions.read(c, 1, today, "daily")["hidden"], 0)

    def test_no_demo_catchup_in_team(self):
        self.simulate()
        delivery.catch_up(self.at + dt.timedelta(hours=1))
        with s.db() as c:
            self.assertFalse(editions.index(c, 1))
            self.assertFalse(c.execute("SELECT 1 FROM deliveries").fetchone())

    def test_wake_on_schedule_collects_first(self):
        async def collect():
            with s.db() as c:
                s.put(c, dict(title="Wake-up story", type="ai", source="OpenAI"), 0, "openai")

        with patch("labbrief.notifications.delivery.refresh", side_effect=collect) as refresh:
            asyncio.run(delivery.resume_demo(self.at))
            refresh.assert_awaited_once()
        with s.db() as c:
            report = editions.read(c, 1, str(self.at.date()), "daily")
            self.assertIn("Wake-up story", s.pack(report))
            self.assertEqual(report["mode"], "web")

    def test_previews_do_not_suppress_real_first_delivery(self):
        delivery.catch_up(self.at + dt.timedelta(minutes=10))
        self.simulate()
        send = AsyncMock(return_value="accepted")
        asyncio.run(delivery.tick(self.at + dt.timedelta(days=1), send))
        self.assertTrue(
            any(user == "u2" and topic == "paper" for (user, topic, _), kw in send.call_args_list)
        )

    def test_archive_isolation(self):
        with s.db() as c:
            s.put(c, dict(title="personal-only", type="ai", source="私人"), 1, "manual")
            p = s.rules(c, 2)
            p["daily"] = False
            s.save_rules(c, 2, p)
        delivery.catch_up(self.at + dt.timedelta(hours=1))
        with s.db() as c:
            self.assertFalse(editions.index(c, 2))
            self.assertIn("personal-only", s.pack(editions.read(c, 1, str(self.at.date()), "daily")))
            self.assertNotIn("personal-only", s.pack(editions.read(c, 0, str(self.at.date()), "daily")))
            c.execute("UPDATE users SET active=0 WHERE id=1")
        delivery.catch_up(self.at + dt.timedelta(days=1, hours=1))
        with s.db() as c:
            self.assertEqual(len(editions.index(c, 1)), 1)

    def test_journal_issn(self):
        row = {
            "ISSN": ["1549-9618"],
            "title": ["Example"],
            "DOI": "10.1021/example",
            "type": "journal-article",
            "container-title": ["Journal of Chemical Theory\nand Computation"],
            "abstract": "<jats:p>Example text</jats:p>",
        }
        with patch(
            "labbrief.feeds.sources.request_crossref", return_value={"items": [row, dict(row, ISSN=["unrelated"])]}
        ):
            rows = sources.read_source("jctc")
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["journal"], "Journal of Chemical Theory and Computation")
            self.assertEqual(rows[0]["excerpt"], "Example text")
            with self.assertRaises(ValueError):
                sources.read_source("prb")

    def simulate(self):
        s.DEMO = False
        os.environ.update(LAB_SEND="1", LAB_BOT="1", LAB_GROUP_SHARED="1")
        with s.db() as c:
            c.execute("UPDATE switches SET enabled=1 WHERE code IN ('bot','delivery')")
            c.execute("UPDATE users SET wecom='u'||id,password='fake'")
            for uid in [0, 1, 2]:
                p = s.default_rules()
                p["skip_group"] = uid == 1
                s.save_rules(c, uid, p)

    def test_claim_once_and_partial_group_ack(self):
        self.simulate()
        sent = []

        async def transport(user, topic, text):
            sent.append((user, topic))
            if not user and topic == "ai":
                raise TimeoutError()
            return "accepted"

        async def run():
            await delivery.tick(self.at, transport)
            await delivery.tick(self.at, transport)

        asyncio.run(run())
        self.assertEqual(sent.count(("", "ai")), 1)
        self.assertIn(("u1", "ai"), sent)
        self.assertNotIn(("u1", "paper"), sent)
        self.assertIn(("u2", "paper"), sent)
        with s.db() as c:
            self.assertEqual(
                c.execute("SELECT count(*) FROM deliveries WHERE state='uncertain'").fetchone()[0], 1
            )
            s.put(c, dict(type="ai", title="Late incoming", source="OpenAI"), 0, "openai")
        sent.clear()
        asyncio.run(delivery.tick(self.at + dt.timedelta(days=1), transport))
        self.assertCountEqual(sent, [("", "ai"), ("u1", "ai"), ("u2", "ai")])

    def test_leaver_and_split(self):
        self.simulate()
        with s.db() as c:
            row = editor.selection(c, 1)[0][0]
            entries = [dict(row, title="汉" * 700, reason="字" * 900, id=i) for i in range(4)]
            parts = list(delivery.split(entries, "daily", "2026-12-17"))
            self.assertEqual(len(parts), 4)
            self.assertTrue(all(len(p[2].encode()) <= delivery.LIMIT for p in parts))
        sent = []

        async def transport(user, topic, text):
            sent.append(user)
            if user == "u2":
                with s.db() as c:
                    c.execute("UPDATE users SET active=0 WHERE id=2")
            return "accepted"

        asyncio.run(delivery.tick(self.at, transport))
        self.assertEqual(sent.count("u2"), 1)

    def test_bot_binding_and_group_visibility(self):
        self.simulate()
        os.environ["LAB_WECOM_GROUP_ID"] = "g"
        with s.db() as c:
            c.execute("UPDATE users SET wecom=NULL")
            token = s.temp_token(c, 1, "bind", 600)

        def message(n, text, chat="single", who="u1"):
            return wecom.command(
                {
                    "msgid": str(n),
                    "from": {"userid": who},
                    "chattype": chat,
                    "chatid": "g",
                    "text": {"content": text},
                }
            )

        self.assertIsNone(message(1, "绑定 " + token, "group"))
        self.assertIn("已绑定", message(2, "绑定 " + token))
        self.assertIn("失败", message(3, "绑定 " + token, who="u2"))
        self.assertTrue(message(4, "收录 AI https://example.org/abc 开源智能体", "group"))
        self.assertIsNone(message(4, "收录 AI https://example.org/abc 开源智能体", "group"))
        self.assertIsNone(message(5, "收藏 R0001", "group"))
        self.assertIsNone(message(6, "我的周报", "group"))
        self.assertIn("R0001", message(7, "我的周报"))
        message(8, "退订")
        with s.db() as c:
            self.assertEqual(len(editor.week(c, 0)["entries"]), 1)
            self.assertFalse(s.rules(c, 1)["daily"])

    def test_backup(self):
        with s.db() as c:
            s.activity(c, 2, 1, "save")
        asyncio.run(delivery.tick(self.at, AsyncMock()))
        file = self.home / "backup.sqlite3"
        manage.copy_database(s.DB, file)
        with self.assertRaises(FileExistsError):
            manage.copy_database(s.DB, file)
        s.DB = self.home / "restored.sqlite3"
        manage.copy_database(file, s.DB)
        with s.db() as c:
            self.assertEqual(editor.week(c, 2)["entries"][0]["id"], 1)
            self.assertTrue(c.execute("SELECT 1 FROM deliveries").fetchone())
            self.assertEqual(len(editions.index(c, 2)), 1)
            self.assertEqual(s.rules(c, 2)["topics"]["ai"]["enabled"], False)
        s.DEMO = False
        with self.assertRaises(ValueError):
            manage.copy_database(file, self.home / "team.sqlite3")

    def test_weekly_ai_consent_and_scope(self):
        self.simulate()
        with s.db() as c:
            c.execute("UPDATE switches SET enabled=1 WHERE code='summary'")
            s.activity(c, 1, 1, "save")
            s.activity(c, 2, 2, "save")
            s.share(c, 1, 5)
            c.execute(
                "UPDATE activities SET occurred=?", ((self.at - dt.timedelta(hours=1)).isoformat(),)
            )
            for uid in (0, 1, 2):
                p = s.rules(c, uid)
                p.update(
                    weekly=True,
                    week_ai=uid != 2,
                    week_day=self.at.weekday(),
                    week_time="08:00",
                    daily=False,
                )
                s.save_rules(c, uid, p)
        transport = AsyncMock(return_value="accepted")
        with (
            patch("labbrief.recommendations.editor.model_ready", return_value=True),
            patch("labbrief.recommendations.editor.analyze_week", return_value="归纳完成") as ai,
        ):
            asyncio.run(delivery.tick(self.at, transport))
            self.assertEqual(ai.call_count, 3)
            for call in ai.call_args_list:
                self.assertNotIn(2, [e["id"] for e in call.args[0]["entries"]])
        for call in transport.call_args_list:
            user, topic, body = call.args
            if not user:
                self.assertEqual(topic, "ai")
            if user == "u2":
                self.assertNotIn("归纳完成", body)

    def test_weekly_boundary(self):
        with s.db() as c:
            s.activity(c, 1, 1, "save")
            c.execute("UPDATE activities SET occurred=?", (self.at.isoformat(),))
            self.assertFalse(editor.week(c, 1, self.at)["entries"])
            self.assertEqual(editor.week(c, 1, self.at + dt.timedelta(days=7))["entries"][0]["id"], 1)

    def test_model_requires_evidence(self):
        with patch("labbrief.recommendations.editor.model") as model:
            with self.assertRaises(ValueError):
                editor.summarize({"type": "paper", "excerpt": "Only a title", "evidence": "仅题录"})
            model.assert_not_called()

    def test_team_api(self):
        s.DEMO = False
        s.DB = self.home / "team.sqlite3"
        s.init()
        with s.db() as c:
            token = server.invite(c, "Alice", True)

        async def api():
            opts = dict(
                transport=httpx.ASGITransport(app=server.app),
                base_url="http://127.0.0.1",
                headers={"x-lab": "1"},
            )
            async with httpx.AsyncClient(**opts) as a, httpx.AsyncClient(**opts) as b:
                self.assertEqual((await b.post("/api/login", json={"demo": 1})).status_code, 401)
                credentials = {"invite": token, "password": "LongPassExample"}
                self.assertEqual((await a.post("/api/login", json=credentials)).status_code, 200)
                self.assertEqual((await b.post("/api/login", json=credentials)).status_code, 400)
                credentials["invite"] = (await a.post("/api/admin/invite", json={"name": "Bob"})).json()[
                    "token"
                ]
                self.assertEqual((await b.post("/api/login", json=credentials)).status_code, 200)
                private = {"title": "My confidential notes", "topic": "ai"}
                doc = (await b.post("/api/submit", json=private)).json()["id"]
                self.assertNotIn(private["title"], (await a.get("/api/dashboard")).text)
                self.assertEqual((await a.post(f"/api/item/{doc}/save", json={})).status_code, 400)
                self.assertEqual((await b.post(f"/api/item/{doc}/share", json={})).status_code, 200)
                board = (await a.get("/api/dashboard")).json()["board"]
                self.assertEqual(board[0]["actions"], ["Bob 分享"])
                self.assertEqual(
                    (await b.post("/api/rules?group=true", json=s.default_rules())).status_code, 403
                )
                self.assertEqual(
                    (await b.post("/api/admin/switch/ris?on=false", json={})).status_code, 403
                )
                self.assertEqual(
                    (
                        await b.post(
                            "/api/submit", headers={"origin": "https://elsewhere.invalid"}, json=private
                        )
                    ).status_code,
                    403,
                )
                self.assertEqual((await a.post("/api/admin/remove/2", json={})).status_code, 200)
                self.assertEqual((await b.get("/api/dashboard")).status_code, 401)

        asyncio.run(api())
