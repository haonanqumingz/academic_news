"""Integration checks for private ranking, explicit activation and OA requests."""

import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import httpx

import server
from labbrief import editions, store as s
from labbrief.recommendations import editor


def sample():
    return dict(scope="本地测试组", collection="ABCD1234", count=12, limited=False,
                terms=[{"name": "thermal boundary", "count": 8}],
                journals=[], authors=[{"name": "Private Author", "count": 5}])


class Recommendations(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, LAB_DESKTOP_TOKEN="example", LAB_MODEL=""))
        stack.enter_context(patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True))
        stack.enter_context(patch.object(server, "COOKIE", "lab_personal"))
        stack.enter_context(patch.object(server.app.state, "learning_preview", None))
        stack.enter_context(patch("requests.sessions.Session.request", side_effect=AssertionError("offline")))
        stack.enter_context(patch("labbrief.recommendations.editor.trigger_enrich_user"))
        self.learn = stack.enter_context(patch("labbrief.zotero.zotero_learning.learn", side_effect=lambda key: sample()))
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://127.0.0.1:18488", headers={"X-Lab": "1"})
        self.addAsyncCleanup(self.api.aclose)
        s.init()
        with s.db() as c:
            self.rules = s.rules(c, 1)
            self.rules["topics"]["paper"].update(any=["SiC"], exclude=["device"], limit=1, preprints=False)
            s.save_rules(c, 1, self.rules)
            for i, title in enumerate(("SiC thermal boundary resistance", "SiC heat flow",
                                       "SiC thermal boundary device", "Thermal boundary",
                                       "SiC thermal boundary preprint"), 1):
                paper = dict(type="paper", title=title, doi=f"10.1234/demo{i}",
                             source="Test", preprint=i == 5, date=s.now().date().isoformat())
                s.put(c, paper, 0, "npj")
            s.put(c, dict(type="paper", title="Hidden thermal boundary"), 2, "private")
        await self.api.get("/desktop/start?token=example")

    async def preview(self):
        response = await self.api.post("/api/learning/preview", json={"collection": "ABCD1234"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def apply_profile(self):
        data = await self.preview()
        response = await self.api.post("/api/learning/apply", json={"token": data["token"]})
        self.assertEqual(response.json(), {"enabled": True, "active": data["preview"]})

    async def test_preview_does_not_apply_and_rules_still_filter(self):
        with patch("labbrief.zotero.zotero_learning.collections", return_value=[{"key": "ABCD1234", "name": "测试"}]):
            result = (await self.api.get("/api/learning/collections")).json()
            self.assertEqual(result["collections"][0]["key"], "ABCD1234")
        data = await self.preview()
        self.learn.assert_called_once_with("ABCD1234")
        self.assertEqual(data["preview"]["scope"], "本地测试组")
        self.assertTrue(data["preview"]["learnedAt"])
        self.assertEqual([(i["id"], i["before"], i["after"], i["bonus"]) for i in data["changes"]],
                         [(1, None, 1, 2), (2, 1, None, 0)])
        self.assertNotIn("Hidden", str(data))
        self.assertEqual((await self.api.get("/api/learning")).json(), {"enabled": False, "active": None})
        with s.db() as c:
            before = editor.selection(c, 1)[0]
            self.assertEqual([x["id"] for x in before], [2])
            editions.record(c, 1, "daily", s.now(), before, "web")
        response = await self.api.post("/api/learning/apply", json={"token": data["token"]})
        self.assertTrue(response.json()["enabled"])
        s.init()
        dashboard = (await self.api.get("/api/dashboard")).json()
        self.assertEqual([x["id"] for x in dashboard["personal"]], [1])
        self.assertEqual([x["id"] for x in dashboard["today"]["entries"]], [2])
        self.assertIn("Zotero +2", dashboard["personal"][0]["reason"])
        self.assertIn("thermal boundary", str(next(x for x in dashboard["items"] if x["id"] == 1)["learning"]))
        self.assertEqual(dashboard["rules"], self.rules)
        with s.db() as c:
            self.assertEqual([x["id"] for x in editor.candidate_pool(c, 1)[0]], [1, 2])
            picks, rejected = editor.selection(c, 1)
            self.assertEqual([x["id"] for x in picks], [1])
            self.assertEqual(rejected[3], "已排除 · device")
            self.assertEqual(rejected[4], "未匹配关注词")
            self.assertEqual(rejected[5], "已排除预印本")
            self.assertEqual(editor.learning_signals(c, 0, s.visible(c, 0)), {})
            self.assertEqual(editor.selection(c, 1, omit={1})[0][0]["id"], 2)

    async def test_stale_tokens_failed_relearning_and_clear(self):
        old = (await self.preview())["token"]
        await self.apply_profile()
        for body in ({"token": old}, {"token": old, "profile": sample()}):
            self.assertIn((await self.api.post("/api/learning/apply", json=body)).status_code, (400, 422))
        self.learn.side_effect = ValueError("Zotero 连接失败")
        self.assertEqual((await self.api.post("/api/learning/preview", json={})).status_code, 400)
        self.assertTrue((await self.api.get("/api/learning")).json()["enabled"])
        for enabled, first in ((False, 2), (True, 1)):
            result = (await self.api.post("/api/learning/enabled", json={"enabled": enabled})).json()
            self.assertEqual(result["active"]["count"], 12)
            with s.db() as c:
                self.assertEqual(editor.selection(c, 1)[0][0]["id"], first)
        self.learn.side_effect = lambda key: sample()
        token = (await self.preview())["token"]
        cleared = await self.api.post("/api/learning/clear")
        self.assertEqual(cleared.json(), {"active": None, "enabled": False})
        self.assertEqual((await self.api.post("/api/learning/apply", json={"token": token})).status_code, 400)
        with s.db() as c:
            self.assertFalse(c.execute("SELECT * FROM zotero_profile").fetchone())
            self.assertEqual(editor.selection(c, 1)[0][0]["id"], 2)

    async def test_ai_selection_preserves_membership_and_keeps_profile_local(self):
        await self.apply_profile()
        with s.db() as c:
            self.rules["smart_curate"] = True
            self.rules["topics"]["paper"]["limit"] = 2
            s.save_rules(c, 1, self.rules)
        reply = json.dumps({"picked": [{"id": 2}, {"id": 1}]})
        with (
            patch("labbrief.llm.load_config", return_value={"model": "mock"}),
            patch("labbrief.llm.configured", return_value=True),
            patch("labbrief.feeds.websearch.configured", return_value=False),
            patch("labbrief.recommendations.editor.model", return_value=reply) as model,
        ):
            editor.curate_user(1, force=True)
        payload = model.call_args.args[1]
        self.assertNotIn("Private Author", str(payload))
        self.assertNotIn("本地测试组", str(payload))
        self.assertEqual([x["id"] for x in payload["candidates"]], [1, 2])
        with s.db() as c:
            self.assertEqual([x["id"] for x in editor.selection(c, 1)[0]], [1, 2])

    async def test_personal_session_and_visibility_required(self):
        with patch("labbrief.papers.open_access.lookup", return_value={"state": "missing"}) as lookup:
            self.assertEqual((await self.api.post("/api/reading/oa/6")).status_code, 400)
            self.assertEqual((await self.api.post("/api/reading/oa/1")).status_code, 403)
            self.assertEqual((await self.api.post("/api/item/1/want")).status_code, 200)
            self.assertEqual((await self.api.post("/api/reading/oa/1", headers={"X-Lab": ""})).status_code, 403)
            with patch.object(s, "PERSONAL", False):
                self.assertEqual((await self.api.get("/api/learning")).status_code, 403)
                self.assertEqual((await self.api.post("/api/learning/preview", json={})).status_code, 403)
                self.assertEqual((await self.api.post("/api/reading/oa/1")).status_code, 403)
            lookup.assert_not_called()
            response = await self.api.post("/api/reading/oa/1", json={"doi": "10.1234/other"})
            self.assertEqual(response.json()["state"], "missing")
            self.assertEqual(lookup.call_args.args[0]["doi"], "10.1234/demo1")
            self.api.cookies.clear()
            self.assertEqual((await self.api.post("/api/learning/clear")).status_code, 401)
            self.assertEqual((await self.api.post("/api/reading/oa/1")).status_code, 401)
            lookup.assert_called_once()
            self.learn.assert_not_called()

    async def test_stars_counter_zotero_without_changing_rules_or_archives(self):
        await self.apply_profile()
        with s.db() as c:
            self.rules["topics"]["paper"]["limit"] = 2
            s.save_rules(c, 1, self.rules)
            editions.record(c, 1, "daily", s.now(), editor.selection(c, 1)[0], "web")
            s.mark_reading(c, 1, 4, "read")
        for stars, order in ((1, [2, 1]), (3, [1, 2]), (5, [1, 2]), (0, [1, 2])):
            result = await self.api.post("/api/reading/rating/4", json={"rating": stars})
            self.assertEqual(result.status_code, 200)
            view = (await self.api.get("/api/dashboard")).json()
            self.assertEqual([row["id"] for row in view["personal"]], order)
            self.assertEqual([row["id"] for row in view["today"]["entries"]], [1, 2])
            self.assertEqual(view["rejected"]["3"], "已排除 · device")
            self.assertEqual(view["rejected"]["5"], "已排除预印本")
            reason = next(row["reason"] for row in view["personal"] if row["id"] == 1)
            self.assertIn("Zotero +2", reason)
            if stars == 3:
                self.assertNotIn("阅读反馈", reason)
            else:
                self.assertIn("阅读反馈 " + {1: "-4", 5: "+4", 0: "+3"}[stars], reason)
            with s.db() as c:
                self.assertEqual([x["id"] for x in editor.candidate_pool(c, 1)[0]], order)
                self.assertEqual(s.rules(c, 1), self.rules)

    async def test_dismissal_filters_cached_ai_and_keeps_feedback_private(self):
        with s.db() as c:
            self.rules["smart_curate"] = True
            self.rules["topics"]["paper"]["limit"] = 2
            s.save_rules(c, 1, self.rules)
            s.mark_reading(c, 1, 4, "read")
            s.rate_paper(c, 1, 4, 1)
            s.activity(c, 1, 1, "save")
            picks = [{"id": 1}, {"id": 2}]
            c.execute("INSERT INTO curations(uid,period,fingerprint,picked,created,rejected_notes,roaming_notes) "
                      "VALUES(1,?,?,?,?,?,?)", (s.now().date().isoformat(), "old", s.pack(picks),
                      s.stamp(), s.pack(picks), s.pack(picks)))
            self.assertEqual([x["id"] for x in editor.selection(c, 1)[0]], [2, 1])
            s.mark_reading(c, 1, 1, "dismiss")
            for field in ("picked", "rejected_notes", "roaming_notes"):
                self.assertEqual(editor.get_curation(c, 1)[field], [{"id": 2}])
            docs = s.visible(c, 1)
            docs[1]["summary"] = "Only abstract"
            for fn in (editor.selection, editor.candidate_pool):
                rows, rejected = fn(c, 1, items=docs)
                self.assertEqual([row["id"] for row in rows], [2])
                self.assertEqual(rejected[1], "不感兴趣")
            s.mark_reading(c, 1, 1, "restore")
            s.rate_paper(c, 1, 4, 5)
            self.assertEqual([x["id"] for x in editor.selection(c, 1)[0]], [1, 2])
            s.mark_reading(c, 1, 4, "dismiss")
        with (
            patch("labbrief.llm.load_config", return_value={"model": "mock"}),
            patch("labbrief.llm.configured", return_value=True),
            patch("labbrief.feeds.websearch.configured", return_value=False),
            patch("labbrief.recommendations.editor.model", return_value=json.dumps({"picked": picks})) as model,
        ):
            editor.curate_user(1, force=True)
        prompt = model.call_args.args[1]
        self.assertEqual([x["id"] for x in prompt["candidates"]], [2, 1])
        for private in ("rating", "activity", "dismiss", "不感兴趣", "阅读反馈"):
            self.assertNotIn(private, str(prompt))
