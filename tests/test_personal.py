"""Offline personal desktop checks with an isolated data directory and no live services."""

import datetime as dt
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

import server
from labbrief import store as s
from labbrief.notifications import delivery


class PersonalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for ctx in (
            patch.dict(
                os.environ,
                LAB_MODE="personal", LAB_HOME=str(home), LAB_DESKTOP_TOKEN="offline-launch",
                LAB_JOBS="0", LAB_WEB_CATCHUP="1", LAB_MODEL="", LAB_BOT="0", LAB_SEND="0",
            ),
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True),
            patch.object(server, "COOKIE", "lab_personal"),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        self.api = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1:18488",
            headers={"X-Lab": "1"},
        )
        self.addAsyncCleanup(self.api.aclose)
        self.at = s.now().replace(hour=8, minute=0, second=0, microsecond=0)

    async def open_app(self):
        response = await self.api.get("/desktop/start?token=offline-launch")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/")
        self.assertIn("httponly", response.headers["set-cookie"].lower())
        self.assertIn("samesite=strict", response.headers["set-cookie"].lower())
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertNotIn("offline-launch", response.headers["set-cookie"])

    async def test_only_loopback_link_can_issue_a_session(self):
        self.assertTrue((await self.api.get("/api/mode")).json()["personal"])
        self.assertEqual((await self.api.get("/api/dashboard")).status_code, 401)
        for path in ("/desktop/start", "/desktop/start?token=wrong", "/desktop/start?token=错误"):
            self.assertEqual((await self.api.get(path)).status_code, 403)
        with patch.dict(os.environ, LAB_DESKTOP_TOKEN=""):
            self.assertEqual((await self.api.get("/desktop/start")).status_code, 403)
        path = "/desktop/start?token=offline-launch"
        self.assertEqual((await self.api.get(path, headers={"host": "example.org"})).status_code, 403)
        remote = httpx.ASGITransport(app=server.app, client=("192.0.2.1", 54321))
        async with httpx.AsyncClient(transport=remote, base_url=self.api.base_url) as nonlocal_client:
            self.assertEqual((await nonlocal_client.get(path)).status_code, 403)
        await self.open_app()
        await self.open_app()
        self.assertEqual((await self.api.get("/api/dashboard")).status_code, 200)
        with s.db() as c:
            tokens = c.execute("SELECT purpose,digest FROM tokens").fetchall()
            expected_digest = s.sha(self.api.cookies[server.COOKIE])
            self.assertEqual([tuple(r) for r in tokens], [("session", expected_digest)])
        async with server.lifespan(server.app):
            self.assertEqual((await self.api.get("/api/dashboard")).status_code, 401)

    async def test_fresh_install_preferences_and_offline_favorites(self):
        await self.open_app()
        view = (await self.api.get("/api/dashboard")).json()
        self.assertTrue(view["personalMode"])
        self.assertTrue(view["user"]["admin"])
        self.assertFalse(view["items"] or view["personal"] or view["today"] or view["outbound"])
        rules = view["rules"]
        self.assertTrue(rules["topics"]["paper"]["preprints"])
        self.assertIn("SiC", rules["topics"]["paper"]["any"])
        self.assertFalse(view["modules"]["ai"] or rules["topics"]["ai"]["enabled"])
        self.assertFalse(view["llm"]["autoDaily"] or rules["smart_curate"])
        rules["topics"]["ai"]["enabled"] = True
        rules["topics"]["paper"]["any"] = ["SiC"]
        self.assertEqual((await self.api.post("/api/rules", json=rules)).status_code, 200)
        item = {"title": "SiC thermal conductivity", "topic": "paper", "excerpt": "待对照原文"}
        doc = (await self.api.post("/api/submit", json=item)).json()["id"]
        self.assertEqual((await self.api.post(f"/api/item/{doc}/save")).status_code, 200)
        s.init()
        view = (await self.api.get("/api/dashboard")).json()
        self.assertEqual(view["rules"]["topics"]["paper"]["any"], ["SiC"])
        self.assertTrue(view["modules"]["ai"])
        self.assertEqual(view["personal"][0]["id"], doc)
        self.assertTrue(view["items"][0]["private"])
        self.assertEqual(view["items"][0]["evidence"], "个人摘录")
        self.assertEqual((await self.api.get("/api/week")).json()["entries"][0]["id"], doc)
        self.assertEqual((await self.api.post(f"/api/item/{doc}/unsave")).status_code, 200)
        self.assertFalse((await self.api.get("/api/week")).json()["entries"])

    async def test_team_and_external_features_are_blocked_for_personal_admin(self):
        await self.open_app()
        item = {"title": "SiC", "topic": "paper", "public": True}
        requests = {
            "/api/login": {"demo": 1}, "/api/submit": item, "/api/item/1/share": {},
            "/api/admin/invite": {"name": "Other"}, "/api/admin/remove/2": {},
            "/api/rules?group=true": s.default_rules(), "/api/analysis?group=true": {},
            "/api/admin/connect": {}, "/api/admin/pair-group": {}, "/api/admin/detach-group": {},
            "/api/admin/wecom/test-group-brief": {}, "/api/bind": {}, "/api/unbind": {},
            "/api/admin/switch/delivery?on=true": {}, "/api/admin/switch/bot?on=true": {},
            "/api/admin/switch/summary?on=true": {}, "/api/wechrss/login/start": {},
            "/api/wechrss/login/cancel": {}, "/api/wechrss/logout": {},
        }
        for path, payload in requests.items():
            with self.subTest(path=path):
                self.assertEqual((await self.api.post(path, json=payload)).status_code, 403)
        with s.db() as c:
            self.assertEqual(c.execute("SELECT mode FROM settings_lab").fetchone()[0], "personal")
            self.assertEqual(c.execute("SELECT count(*) FROM users").fetchone()[0], 1)
            self.assertFalse(c.execute("SELECT 1 FROM evidence").fetchone())
        self.assertEqual((await self.api.post("/api/admin/switch/prl?on=false")).status_code, 200)

    async def test_ablesci_checkin_resets_at_beijing_midnight(self):
        await self.open_app()
        path = "/api/ablesci/checkin"
        before = dt.datetime(2026, 12, 25, 15, 59, 59, tzinfo=dt.timezone.utc).astimezone(s.CN)
        mark = {"date": "2026-12-25", "checked": True}
        with patch("labbrief.store.now", return_value=before) as clock:
            self.assertFalse((await self.api.get("/api/ablesci")).json()["checked"])
            for checked in (True, True, False, True):
                result = await self.api.post(path, json={**mark, "checked": checked})
                self.assertIs(result.json()["checked"], checked)
            clock.return_value = before + dt.timedelta(seconds=1)
            self.assertEqual((await self.api.post(path, json=mark)).status_code, 400)
            view = (await self.api.get("/api/dashboard")).json()["ablesci"]
            self.assertEqual(view, {"today": "2026-12-26", "checked": False, "items": []})

    @patch("socket.socket.connect", side_effect=AssertionError("no external connections"))
    async def test_ablesci_local_request_survives_restart_without_reposting(self, connect):
        await self.open_app()
        item = {"topic": "paper", "title": "SiC interfaces", "doi": "10.1234/test"}
        doc = (await self.api.post("/api/submit", json=item)).json()["id"]
        path = f"/api/ablesci/request/{doc}"
        for state in ("pending", "pending", "posted"):
            response = await self.api.post(path, json={"state": state})
            rows = response.json()["items"]
            self.assertEqual([(r["doc"], r["state"]) for r in rows], [(doc, state)])
        async with server.lifespan(server.app):
            await self.open_app()
            self.assertEqual((await self.api.get("/api/ablesci")).json()["items"], rows)
            received = await self.api.post(path, json={"state": "received"})
            self.assertEqual(received.json()["items"][0]["state"], "received")
            self.assertFalse((await self.api.post(path, json={"state": "remove"})).json()["items"])
            self.assertEqual((await self.api.get("/api/dashboard")).json()["items"][0]["id"], doc)
        connect.assert_not_called()

    async def test_ablesci_requires_personal_session_visible_paper_and_valid_state(self):
        path = "/api/ablesci"
        self.assertEqual((await self.api.get(path)).status_code, 401)
        await self.open_app()
        mark = {"date": s.now().date().isoformat(), "checked": True}
        with patch.object(s, "PERSONAL", False):
            self.assertEqual((await self.api.get(path)).status_code, 403)
            self.assertEqual((await self.api.post(path + "/checkin", json=mark)).status_code, 403)
        with s.db() as c:
            clue = s.put(c, dict(type="clue", topic="paper", title="新闻线索"), 1, "manual:1")
            private = s.put(c, dict(type="paper", title="Other owner"), 2, "ris")
        for doc in (clue, private):
            response = await self.api.post(f"{path}/request/{doc}", json={"state": "pending"})
            self.assertEqual(response.status_code, 400)
        invalid = await self.api.post(f"{path}/request/{clue}", json={"state": "unknown"})
        self.assertEqual(invalid.status_code, 422)
        self.assertFalse((await self.api.get(path)).json()["items"])

    async def test_manual_sync_after_missed_empty_edition(self):
        await self.open_app()
        late = self.at + dt.timedelta(hours=2)
        with patch("labbrief.notifications.delivery.refresh", new_callable=AsyncMock) as refresh:
            await delivery.resume_demo(late)
            refresh.assert_not_called()
        self.assertIsNone((await self.api.get("/api/dashboard")).json()["today"])
        paper = {"title": "SiC thermal conductivity", "type": "paper", "source": "PRL"}
        with patch("labbrief.recommendations.editor.read_source", return_value=[paper]), patch("labbrief.store.now", return_value=late):
            response = await self.api.post("/api/admin/refresh?code=prl")
        self.assertEqual(response.status_code, 200)
        view = (await self.api.get("/api/dashboard")).json()
        self.assertEqual(view["today"]["entries"][0]["title"], paper["title"])
        self.assertEqual(view["today"]["mode"], "catchup")
        self.assertFalse(view["groupEditions"] or view["group"])

    async def test_later_scheduled_sync_fills_missing_morning_report(self):
        late = self.at + dt.timedelta(hours=1)
        paper = {"type": "paper", "title": "Phonon transport in silicon carbide"}
        with (
            patch("labbrief.recommendations.editor.read_source", return_value=[paper]) as fetch,
            patch("labbrief.store.now", return_value=late),
        ):
            await delivery.refresh()
        self.assertEqual(
            {call.args[0] for call in fetch.call_args_list},
            {code for code, source in s.SOURCES.items() if source[1] == "paper"},
        )
        with s.db() as c:
            rows = c.execute("SELECT uid,mode FROM editions").fetchall()
            self.assertEqual([tuple(r) for r in rows], [(1, "catchup")])

    async def test_scheduled_digest_is_private_even_with_outbound_environment(self):
        with s.db() as c:
            s.put(c, {"type": "paper", "title": "SiC interfaces"}, 1, "manual:1")
            c.execute("UPDATE switches SET enabled=1 WHERE code='delivery'")
        transport = AsyncMock()
        with patch.dict(os.environ, LAB_SEND="1", LAB_BOT="1", LAB_SEND_GROUP="1"):
            await delivery.tick(self.at, transport)
            await delivery.tick(self.at, transport)
        transport.assert_not_called()
        with s.db() as c:
            rows = c.execute("SELECT uid,state FROM deliveries").fetchall()
            self.assertEqual([tuple(r) for r in rows], [(1, "preview")])

    async def test_api_key_and_private_snippets_never_trigger_unrequested_calls(self):
        await self.open_app()
        cfg = {"provider": "ollama", "model": "local"}
        with patch("labbrief.recommendations.editor.trigger_enrich_user") as trigger:
            self.assertFalse((await self.api.post("/api/llm/config", json=cfg)).json()["autoDaily"])
            with s.db() as c:
                snippet = dict(
                    type="paper", title="SiC interfaces", url="https://example.org",
                    excerpt="A search snippet", evidence="联网检索",
                )
                s.put(c, snippet, 1, "websearch")
            self.assertEqual((await self.api.get("/api/dashboard")).status_code, 200)
            trigger.assert_not_called()
