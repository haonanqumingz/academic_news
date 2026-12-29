"""Reading marks, personal recommendations and archived issues (offline)."""

import datetime as dt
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


class ReadingStates(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        home = Path(enter(tempfile.TemporaryDirectory()))
        enter(patch.dict(os.environ, LAB_DESKTOP_TOKEN="example", LAB_MODEL=""))
        enter(patch.multiple(s, PERSONAL=True, DEMO=False, DATA=home, DB=home / "personal.sqlite3"))
        enter(patch.object(server, "COOKIE", "lab_personal"))
        enter(patch("labbrief.recommendations.editor.trigger_enrich_user"))
        self.send = enter(patch("requests.sessions.Session.send", side_effect=AssertionError("offline")))
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://127.0.0.1:18488", headers={"X-Lab": "1"})
        self.addAsyncCleanup(self.api.aclose)
        s.init()
        with s.db() as c:
            prefs = s.rules(c, 1)
            prefs["topics"]["paper"].update(any=[], exclude=["electrodes"], limit=1)
            s.save_rules(c, 1, prefs)
            for title in ("Thermal boundary resistance", "Thermal boundary scattering",
                          "Silicon vacancy relaxation", "Thermal boundary in electrodes"):
                s.put(c, dict(type="paper", title=title, date=s.now().date().isoformat()), 1, "manual")
            s.put(c, dict(type="clue", topic="paper", title="A clue"), 1, "manual")
            s.put(c, dict(type="paper", title="Private paper"), 2, "manual")
        await self.api.get("/desktop/start?token=example")

    async def mark(self, action, doc=1, status=200):
        res = await self.api.post(f"/api/item/{doc}/{action}", json={})
        self.assertEqual(res.status_code, status, res.text)
        with s.db() as c:
            return s.visible(c, 1).get(doc, {}).get("activity", {})

    async def dashboard(self):
        res = await self.api.get("/api/dashboard")
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    async def rate(self, rating, doc=1, status=200):
        res = await self.api.post(f"/api/reading/rating/{doc}", json={"rating": rating})
        self.assertEqual(res.status_code, status, res.text)
        if status == 200:
            self.assertEqual(res.json(), {"ok": True})

    async def check_feedback(self, rating=0, **counts):
        view = await self.dashboard()
        expected = dict(saved=0, wanted=0, read=0, dismissed=0, positive=0, neutral=0, negative=0)
        self.assertEqual(view["feedbackCounts"], {**expected, **counts})
        item = next(o for o in view["items"] if o["id"] == 1)
        self.assertEqual(item["rating"], rating)
        activity = item["activity"]
        if rating:
            dt.datetime.fromisoformat(activity["rated"])
        else:
            self.assertNotIn("rated", activity)
        return activity

    async def test_independent_favorite_and_mutually_exclusive_reading_marks(self):
        saved = await self.mark("save")
        wanted = await self.mark("want")
        self.assertEqual(set(wanted), {"save", "want"})
        self.assertEqual(await self.mark("want"), wanted)
        self.assertEqual(set(await self.mark("unsave")), {"want"})
        self.assertEqual(set(await self.mark("read")), {"read"})
        self.assertEqual(set(await self.mark("want")), {"want"})
        self.assertEqual(set(await self.mark("save")), {"save", "want"})
        read = await self.mark("read")
        s.init()
        self.assertEqual(await self.mark("read"), read)
        await self.check_feedback(read=1)
        with s.db() as c:
            entries = editor.week(c, 1)["entries"]
            self.assertEqual(len(entries), 1)
            self.assertCountEqual(entries[0]["actions"], ["收藏", "已读"])
        self.assertEqual(set(await self.mark("unmark")), set(saved))
        self.assertEqual(set(await self.mark("unmark")), {"save"})
        self.assertEqual(await self.mark("unsave"), {})

    async def test_dismissal_clears_want_but_keeps_favorite(self):
        saved = await self.mark("save")
        await self.mark("want")
        dismissed = await self.mark("dismiss")
        self.assertEqual(set(dismissed), {"save", "dismiss"})
        dt.datetime.fromisoformat(dismissed["dismiss"])
        s.init()
        self.assertEqual(await self.check_feedback(dismissed=1), dismissed)
        for action in ("want", "read", "unmark"):
            self.assertEqual(await self.mark(action, status=400), dismissed)
        self.assertEqual(await self.mark("restore"), saved)
        self.assertEqual(await self.check_feedback(saved=1), saved)
        await self.mark("want")
        await self.check_feedback(wanted=1)
        self.send.assert_not_called()

    async def test_change_rating_and_clear_without_losing_read(self):
        await self.rate(4, status=400)
        await self.mark("want")
        await self.rate(5, status=400)
        await self.rate(0, status=400)
        await self.check_feedback(wanted=1)
        await self.mark("save")
        read = await self.mark("read")
        for stars, category in ((1, "negative"), (2, "negative"), (3, "neutral"),
                                (4, "positive"), (5, "positive")):
            await self.rate(stars)
            marks = await self.check_feedback(stars, **{category: 1})
            self.assertEqual(marks["read"], read["read"])
        await self.rate(0)
        s.init()
        self.assertEqual(await self.check_feedback(read=1), read)
        self.send.assert_not_called()

    async def test_dismissal_preserves_rating_until_restored(self):
        await self.mark("save")
        await self.mark("read")
        await self.rate(4)
        original = await self.check_feedback(4, positive=1)
        await self.mark("dismiss")
        s.init()
        dismissed = await self.check_feedback(4, dismissed=1)
        self.assertEqual(set(dismissed), {"save", "read", "rated", "dismiss"})
        for rating in (0, 1):
            await self.rate(rating, status=400)
        for action in ("want?clear_rating=4", "unmark?clear_rating=4"):
            self.assertEqual(await self.mark(action, status=400), dismissed)
        await self.mark("restore")
        self.assertEqual(await self.check_feedback(4, positive=1), original)
        await self.rate(2)
        await self.check_feedback(2, negative=1)
        self.send.assert_not_called()

    async def test_changing_rated_read_requires_confirmation_of_current_rating(self):
        for action in ("want", "unmark"):
            with self.subTest(action=action):
                await self.mark("read")
                await self.rate(5)
                await self.rate(3)
                original = await self.check_feedback(3, neutral=1)
                self.assertEqual(await self.mark(action, status=400), original)
                self.assertEqual(await self.mark(action + "?clear_rating=5", status=400), original)
                self.assertEqual(await self.check_feedback(3, neutral=1), original)
                await self.mark(action + "?clear_rating=3")
                s.init()
                activity = await self.check_feedback(wanted=int(action == "want"))
                self.assertEqual(set(activity), {"want"} if action == "want" else set())

    async def test_rating_requires_a_strict_integer(self):
        await self.mark("read")
        await self.rate(4)
        original = await self.check_feedback(4, positive=1)
        for value in (-1, 6, 3.0, 2.5, "5", True, False, None, [], {}):
            with self.subTest(value=value):
                res = await self.api.post("/api/reading/rating/1", json={"rating": value})
                self.assertIn(res.status_code, (400, 422), res.text)
        self.assertEqual(await self.check_feedback(4, positive=1), original)

    async def test_weekly_report_keeps_ratings_and_dismissals_private(self):
        await self.mark("read")
        await self.rate(5)
        await self.mark("save", 2)
        await self.mark("dismiss", 2)
        await self.mark("dismiss", 3)
        report = await self.api.get("/api/week")
        self.assertEqual(report.status_code, 200, report.text)
        entries = report.json()["entries"]
        self.assertEqual({e["id"]: e["actions"] for e in entries}, {1: ["已读"], 2: ["收藏"]})
        for entry in entries:
            self.assertNotIn("rating", entry)
            self.assertTrue({"rated", "dismiss"}.isdisjoint(entry.get("activity", {})))
            self.assertNotRegex(editor.render(entry, weekly=True), r"评价|评分|不感兴趣|[★☆]|[1-5]\s*星")
        await self.check_feedback(5, positive=1, dismissed=2)

    async def test_rule_ranking_uses_current_feedback_without_rewriting_issues(self):
        with s.db() as c:
            before = editor.selection(c, 1)[0]
            self.assertEqual([i["id"] for i in before], [3])
            editions.record(c, 1, "daily", s.now(), before, "web")
            s.activity(c, 1, 1, "save")  # Pre-upgrade favorite.
        for action, bonus in (("save", 1), ("want", 2), ("read", 3)):
            await self.mark(action)
            view = await self.dashboard()
            self.assertEqual([x["id"] for x in view["personal"]], [2])
            self.assertIn(f"阅读反馈 +{bonus}", view["personal"][0]["reason"])
            item = next(x for x in view["items"] if x["id"] == 2)
            self.assertEqual(item["feedback"]["bonus"], bonus)
            self.assertIn("thermal", str(item["feedback"]["reasons"]).lower())
            self.assertEqual(view["rejected"]["4"], "已排除 · electrodes")
        self.assertEqual(view["rejected"]["1"], "已读")
        with s.db() as c:
            pool, _ = editor.candidate_pool(c, 1)
            self.assertEqual([x["id"] for x in pool], [2, 3])
            self.assertEqual(editor.feedback_signals(0, s.visible(c, 1)), {})
        await self.mark("read", 3)
        self.assertEqual([x["id"] for x in (await self.dashboard())["today"]["entries"]], [3])
        await self.mark("unmark", 3)
        await self.mark("unmark")
        await self.mark("unsave")
        view = await self.dashboard()
        self.assertEqual([x["id"] for x in view["personal"]], [3])
        self.assertFalse(any("feedback" in i for i in view["items"]))

    async def test_existing_ai_picks_rerank_and_respect_read_and_exclusion(self):
        with s.db() as c:
            prefs = s.rules(c, 1)
            prefs["smart_curate"] = True
            prefs["topics"]["paper"]["limit"] = 3
            s.save_rules(c, 1, prefs)
            c.execute("INSERT INTO curations(uid,period,fingerprint,picked,created,roaming_notes) "
                      "VALUES(1,?,?,?,?,?)", (s.now().date().isoformat(), "test",
                      s.pack([{"id": i} for i in (3, 4, 1, 2)]), s.stamp(), s.pack([{"id": 1}])))
        await self.mark("read")
        view = await self.dashboard()
        self.assertEqual([x["id"] for x in view["personal"]], [2, 3])
        self.assertEqual(view["curation"]["roamingNotes"], [])
        await self.mark("unmark")
        self.assertEqual([x["id"] for x in (await self.dashboard())["personal"]], [3, 1, 2])

    async def test_read_only_abstract_does_not_hide_remaining_metadata(self):
        await self.mark("read")
        with s.db() as c:
            docs = s.visible(c, 1)
            docs[1]["summary"] = "Only abstract"
            for fn in (editor.selection, editor.candidate_pool):
                rows, rejected = fn(c, 1, items=docs)
                self.assertEqual(rows[0]["id"], 2)
                self.assertEqual(rejected[1], "已读")

    async def test_nonpapers_invisible_and_team(self):
        for doc in (5, 6, 999):
            for action in ("want", "dismiss", "restore"):
                self.assertFalse(await self.mark(action, doc, 400))
            await self.rate(3, doc, 400)
        await self.mark("save", 5)
        await self.check_feedback()
        with patch.object(s, "PERSONAL", False):
            for action in ("read", "dismiss", "restore"):
                self.assertFalse(await self.mark(action, status=403))
            await self.rate(3, status=403)

    async def test_marks_and_rating_require_session_and_request_header(self):
        await self.mark("read")
        for path, data in (("/api/item/1/dismiss", {}), ("/api/reading/rating/1", {"rating": 1})):
            res = await self.api.post(path, headers={"X-Lab": ""}, json=data)
            self.assertEqual(res.status_code, 403)
        await self.check_feedback(read=1)
        self.api.cookies.clear()
        await self.mark("dismiss", status=401)
        await self.rate(4, status=401)
