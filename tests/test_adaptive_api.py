"""Personal automatic weights, ranking and privacy using only synthetic local records."""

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


URL = "/api/reading/weights"
NOW = s.now().replace(hour=12, minute=0, second=0, microsecond=0)
YESTERDAY = NOW - dt.timedelta(days=1)
OLD = NOW - dt.timedelta(days=90)
JOURNAL = "Surface Letters"
CONTROL = "Optics Reports"


def paper(c, title, journal="", date=NOW, **extra):
    return s.put(c, dict(type="paper", title=title, journal=journal, date=date.date().isoformat(),
                         source="Test feed", **extra), 0, "manual")


class AdaptiveAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        home = Path(enter(tempfile.TemporaryDirectory()))
        enter(patch.dict(os.environ, LAB_DESKTOP_TOKEN="example", LAB_MODEL=""))
        enter(patch.multiple(s, PERSONAL=True, DEMO=False, DATA=home, DB=home / "personal.sqlite3"))
        enter(patch.object(s, "now", return_value=NOW))
        enter(patch.object(editor, "now", return_value=NOW))
        enter(patch.object(server, "COOKIE", "lab_personal"))
        enter(patch("labbrief.recommendations.editor.trigger_enrich_user"))
        enter(patch("labbrief.llm.load_config", return_value=None))
        enter(patch("labbrief.feeds.websearch.load_config", return_value=None))
        self.send = enter(patch("requests.sessions.Session.send", side_effect=AssertionError("offline")))
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://127.0.0.1:18488", headers={"X-Lab": "1"})
        self.addAsyncCleanup(self.api.aclose)
        s.init()
        with s.db() as c:
            self.rules = s.rules(c, 1)
            self.rules["topics"]["paper"].update(any=[], exclude=["electrodes"], preprints=False, limit=2)
            s.save_rules(c, 1, self.rules)
        await self.api.get("/desktop/start?token=example")

    async def asyncTearDown(self):
        self.send.assert_not_called()

    async def get(self, url=URL):
        response = await self.api.get(url)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def toggle(self, enabled):
        response = await self.api.post(URL, json={"enabled": enabled})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"ok": True, "enabled": enabled})

    def source_history(self, stars):
        with s.db() as c:
            with patch.object(s, "now", return_value=YESTERDAY):
                for title in ("Exciton dynamics", "Vacancy relaxation", "Elastic anisotropy"):
                    paper(c, title, JOURNAL, YESTERDAY)
                editions.record(c, 1, "daily", YESTERDAY, s.visible(c, 1).values(), "web")
            for doc in (1, 2, 3):
                s.mark_reading(c, 1, doc, "read")
                s.rate_paper(c, 1, doc, stars)
            paper(c, "Magnon dispersion", JOURNAL)
            paper(c, "Plasmon confinement", CONTROL, NOW if stars >= 4 else YESTERDAY)
            paper(c, "Graphene electrodes", JOURNAL)
            paper(c, "Nanotube curvature", JOURNAL, preprint=True)
            if stars >= 4:
                # Equalize the pre-existing journal bonus, without adding recent training examples.
                with patch.object(s, "now", return_value=OLD):
                    for title in ("Oblique incidence", "Polarized radiation"):
                        doc = paper(c, title, CONTROL, OLD)
                        s.mark_reading(c, 1, doc, "read")
            docs = s.visible(c, 1)
            self.assertEqual(editor.match(docs[4], self.rules, s.modules(c)),
                             editor.match(docs[5], self.rules, s.modules(c)))
            return docs, editions.read(c, 1, YESTERDAY.date().isoformat(), "daily", docs)

    def check_source(self, weights, positive):
        self.assertTrue(weights["enabled"])
        self.assertEqual(weights["days"], 84)
        self.assertEqual((weights["topicSamples"], weights["sourceSamples"]), (3, 3))
        row, = weights["sources"]
        self.assertEqual(row["name"].casefold(), JOURNAL.casefold())
        self.assertEqual(row["recommended"], 3)
        self.assertCountEqual(row["ids"], [1, 2, 3])
        self.assertEqual((row["positive"], row["negative"]), (3, 0) if positive else (0, 3))
        self.assertGreater(row["bonus"] if positive else -row["bonus"], 0)
        return row

    def check_order(self, view, order, bonus=None):
        self.assertEqual([p["id"] for p in view["personal"]], order)
        target = next(p for p in view["personal"] if p["id"] == 4)
        docs = {o["id"]: o for o in view["items"]}
        self.assertNotIn("adaptive", docs[5])
        if bonus is None:
            self.assertNotIn("自动调权", target["reason"])
            self.assertFalse(any("adaptive" in obj for obj in docs.values()))
        else:
            self.assertIn("自动调权", target["reason"])
            hit = docs[4]["adaptive"]
            self.assertAlmostEqual(hit["bonus"], bonus)
            self.assertTrue(hit["reasons"])
            self.assertTrue(all(isinstance(r, str) and r for r in hit["reasons"]))

    async def test_positive_source_breaks_tie_and_toggle_preserves_history(self):
        docs, archived = self.source_history(5)
        row = self.check_source(await self.get(), positive=True)
        active = await self.get("/api/dashboard")
        self.check_order(active, [4, 5], row["bonus"])
        self.assertEqual(active["rejected"]["6"], "已排除 · electrodes")
        self.assertEqual(active["rejected"]["7"], "已排除预印本")
        self.assertFalse(any("adaptive" in o for o in active["items"] if o["id"] in (6, 7)))
        await self.toggle(False)
        s.init()
        self.assertFalse((await self.get())["enabled"])
        previous = await self.get("/api/dashboard")
        self.check_order(previous, [5, 4])
        self.assertEqual(previous["rules"], self.rules)
        self.assertEqual(previous["feedbackCounts"], active["feedbackCounts"])
        await self.toggle(True)
        s.init()
        self.check_order(await self.get("/api/dashboard"), [4, 5], row["bonus"])
        with s.db() as c:
            self.assertEqual(s.visible(c, 1), docs)
            self.assertEqual(s.rules(c, 1), self.rules)
            self.assertEqual(editions.read(c, 1, archived["period"], "daily"), archived)

    async def test_low_stars_downrank_an_unrelated_title_from_the_same_journal(self):
        self.source_history(1)
        row = self.check_source(await self.get(), positive=False)
        self.check_order(await self.get("/api/dashboard"), [5, 4], row["bonus"])
        await self.toggle(False)
        self.check_order(await self.get("/api/dashboard"), [4, 5])

    async def test_manual_papers_contribute_topics_without_requiring_a_daily_issue(self):
        with s.db() as c:
            for material in ("quartz", "sapphire", "diamond"):
                doc = paper(c, f"Thermal conductivity in {material}")
                s.mark_reading(c, 1, doc, "read")
                s.rate_paper(c, 1, doc, 5)
            paper(c, "Thermal conductivity in silicon")
            paper(c, "Photonic band gaps")
        weights = await self.get()
        self.assertEqual((weights["topicSamples"], weights["sourceSamples"]), (3, 0))
        self.assertEqual(weights["sources"], [])
        topic = next(r for r in weights["topics"] if r["name"].casefold() == "thermal conductivity")
        self.assertCountEqual(topic["ids"], [1, 2, 3])
        self.assertEqual((topic["positive"], topic["negative"]), (3, 0))
        self.assertGreater(topic["bonus"], 0)
        view = await self.get("/api/dashboard")
        self.assertEqual(view["personal"][0]["id"], 4)
        self.assertIn("自动调权", view["personal"][0]["reason"])
        self.assertGreater(next(o for o in view["items"] if o["id"] == 4)["adaptive"]["bonus"], 0)

    async def test_weights_are_not_exported_to_models_issues_weekly_or_group(self):
        self.source_history(5)
        self.check_source(await self.get(), positive=True)
        with s.db() as c:
            selected, _ = editor.selection(c, 1)
            self.assertEqual([p["id"] for p in selected], [4, 5])
            editions.record(c, 1, "daily", NOW, selected, "web")
            archive = editions.read(c, 1, NOW.date().isoformat(), "daily")
            public = {i: o for i, o in s.visible(c, 0).items() if i in (4, 5)}
            group, _ = editor.selection(c, 0, pref=self.rules, items=public)
            self.assertEqual([p["id"] for p in group], [5, 4])
            prefs = s.rules(c, 1)
            prefs["smart_curate"] = True
            s.save_rules(c, 1, prefs)
        with (patch("labbrief.llm.load_config", return_value={"model": "mock"}),
              patch("labbrief.llm.configured", return_value=True),
              patch("labbrief.recommendations.editor.model", return_value='{"picked":[{"id":5},{"id":4}]}') as model):
            editor.curate_user(1, force=True)
        model.assert_called_once()
        payload = model.call_args.args[1]
        self.assertEqual([x["id"] for x in payload["candidates"]], [4, 5])
        # The model returned [5, 4]. Only the local presentation order changes.
        with s.db() as c:
            self.assertEqual([x["id"] for x in editor.get_curation(c, 1)["picked"]], [5, 4])
            self.assertEqual([x["id"] for x in editor.selection(c, 1)[0]], [4, 5])
        await self.toggle(False)
        with s.db() as c:
            self.assertEqual([x["id"] for x in editor.selection(c, 1)[0]], [5, 4])
        weekly = await self.get("/api/week")
        self.assertTrue(weekly["entries"])
        for output in (payload, archive, weekly, group):
            self.assertNotIn("自动调权", str(output))
            self.assertNotIn("adaptive", str(output))
            self.assertNotIn('"bonus"', s.pack(output))

    async def test_requires_personal_session_and_strict_boolean(self):
        self.assertEqual(await self.get(), dict(enabled=True, days=84, topics=[], sources=[],
                                                topicSamples=0, sourceSamples=0))
        for value in (0, 1, "false", "true", None, [], {}):
            with self.subTest(value=value):
                res = await self.api.post(URL, json={"enabled": value})
                self.assertIn(res.status_code, (400, 422), res.text)
        res = await self.api.post(URL, json={"enabled": False}, headers={"X-Lab": ""})
        self.assertEqual(res.status_code, 403)
        self.assertTrue((await self.get())["enabled"])
        with patch.object(s, "PERSONAL", False):
            self.assertEqual((await self.api.get(URL)).status_code, 403)
            self.assertEqual((await self.api.post(URL, json={"enabled": False})).status_code, 403)
        with s.db() as c:
            c.execute("INSERT INTO users(id,name) VALUES(2,'Other')")
            token = s.temp_token(c, 2, "session", 86400)
        self.api.cookies.clear()
        self.api.cookies.set(server.COOKIE, token)
        self.assertEqual((await self.api.get(URL)).status_code, 403)
        self.assertEqual((await self.api.post(URL, json={"enabled": False})).status_code, 403)
        self.api.cookies.clear()
        self.assertEqual((await self.api.get(URL)).status_code, 401)
        self.assertEqual((await self.api.post(URL, json={"enabled": False})).status_code, 401)
