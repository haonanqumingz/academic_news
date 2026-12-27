"""Exercise project-specific learning through the local app with synthetic papers only."""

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


NOW = s.now().replace(hour=12, minute=0, second=0, microsecond=0)
YESTERDAY = NOW - dt.timedelta(days=1)
PROJECTS = "/api/reading/projects"
OPTIONS = "/api/reading/recommendations"
BOARD = "/api/dashboard"
ASSIGN = "/api/reading/project/"
INSIGHTS = "/api/reading/insights"
WEIGHTS = "/api/reading/weights"


def paper(c, title, tag="", **extra):
    return s.put(c, dict(title=title, type="paper", tags=[tag] if tag else [],
                         source="Test feed", date=NOW.date().isoformat(), **extra), 0, "manual")


class ProjectAPI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        home = Path(enter(tempfile.TemporaryDirectory()))
        enter(patch.dict(os.environ, LAB_DESKTOP_TOKEN="test", LAB_MODEL=""))
        enter(patch.multiple(s, PERSONAL=True, DEMO=False, DATA=home, DB=home / "personal.sqlite3"))
        enter(patch.object(server, "COOKIE", "lab_personal"))
        enter(patch("labbrief.recommendations.editor.trigger_enrich_user"))
        enter(patch("labbrief.llm.load_config", return_value=None))
        enter(patch("labbrief.feeds.websearch.load_config", return_value=None))
        self.send = enter(patch("requests.sessions.Session.send", side_effect=AssertionError("offline")))
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://127.0.0.1:18488", headers={"X-Lab": "1"})
        self.addAsyncCleanup(self.api.aclose)
        s.init()
        await self.api.get("/desktop/start?token=test")
        enter(patch.object(s, "now", return_value=NOW))
        enter(patch.object(editor, "now", return_value=NOW))
        with s.db() as c:
            self.rules = s.rules(c, 1)
            self.rules["topics"]["paper"].update(any=[], exclude=["electrodes"], preprints=False, limit=5)
            s.save_rules(c, 1, self.rules)

    async def asyncTearDown(self):
        self.send.assert_not_called()

    async def call(self, url, body=None):
        res = await self.api.get(url) if body is None else await self.api.post(url, json=body)
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    async def project(self, name, *terms, edit=0):
        result = await self.call(PROJECTS, dict(id=edit, name=name, terms=list(terms)))
        self.assertTrue(result["ok"])
        return result["id"]

    async def docs(self):
        return {o["id"]: o for o in (await self.call(BOARD))["items"]}

    async def test_aliases_do_not_outvote_an_equally_relevant_project(self):
        with s.db() as c:
            doc = paper(c, "Thermal boundary conductance in MOSFETs")
        await self.project("Thermal", "界面热导", "Thermal boundary conductance", "TBC")
        await self.project("Transistor", "MOSFETs")
        self.assertEqual((await self.docs())[doc]["projectId"], 0)

    async def test_automatic_ties_manual_overrides_and_removal_preserve_the_library(self):
        with s.db() as c:
            first = paper(c, "Quartz diffusion")
            second = paper(c, "Quartz and diamond")
            third = paper(c, "Quartz and diamond in sapphire")
            s.mark_reading(c, 1, first, "want")
            s.activity(c, 1, second, "save")
            original = s.visible(c, 1)
        initial = await self.call(BOARD)
        self.assertEqual(initial["projects"], [])
        self.assertEqual(initial["recommendations"], dict(semantic=True, explore=True))
        a = await self.project("Crystal", "quartz", "sapphire")
        b = await self.project("Carbon", "diamond")
        self.assertNotEqual(a, b)
        docs = await self.docs()
        self.assertEqual([docs[i]["projectId"] for i in (first, second, third)], [a, 0, a])
        self.assertFalse(any(o["projectManual"] for o in docs.values()))
        await self.call(ASSIGN + str(first), dict(project=b))
        await self.call(ASSIGN + str(second), dict(project=a))
        await self.call(ASSIGN + str(third), dict(project=0))
        s.init()
        docs = await self.docs()
        self.assertEqual([docs[i]["projectId"] for i in (first, second, third)], [b, a, 0])
        self.assertTrue(all(o["projectManual"] for o in docs.values()))
        self.assertEqual(await self.project("Modified", "quartz", edit=a), a)
        await self.call(ASSIGN + str(third), dict(project=None))
        self.assertEqual((await self.docs())[third]["projectId"], 0)
        await self.call(f"{PROJECTS}/{b}/remove", {})
        row, = (await self.call(BOARD))["projects"]
        self.assertEqual((row["id"], row["name"], row["terms"], row["count"]), (a, "Modified", ["quartz"], 3))
        docs = await self.docs()
        self.assertFalse(docs[first]["projectManual"])
        self.assertTrue(docs[second]["projectManual"])
        self.assertFalse(docs[third]["projectManual"])
        with s.db() as c:
            after = s.visible(c, 1)
            self.assertEqual(after.keys(), original.keys())
            for doc, old in original.items():
                self.assertEqual(after[doc]["activity"], old["activity"])

    async def test_opposing_feedback_for_same_journal_and_topic_stays_in_each_project(self):
        # Create projects after the marks. Historical records must be reusable, never duplicated.
        journal = "Surface Letters"
        with s.db() as c:
            with patch.object(s, "now", return_value=YESTERDAY):
                groups = [[paper(c, f"Thermal conductivity {n}", tag, journal=journal)
                           for n in range(start, start + 3)] for start, tag in ((1, "Atlas"), (4, "Boreal"))]
                editions.record(c, 1, "daily", YESTERDAY, s.visible(c, 1).values(), "web")
            for group, rating in zip(groups, (5, 1)):
                for doc in group:
                    s.mark_reading(c, 1, doc, "read")
                    s.rate_paper(c, 1, doc, rating)
            targets = [paper(c, f"Thermal conductivity in {material}", tag, journal=journal)
                       for material, tag in (("quartz", "Atlas"), ("diamond", "Boreal"), ("sapphire", ""))]
        archive = f"/api/edition/daily/{YESTERDAY.date().isoformat()}"
        before = await self.call(archive)
        a = await self.project("One", "Atlas")
        b = await self.project("Two", "Boreal")
        docs = await self.docs()
        for i, pid in enumerate((a, b)):
            sign = 1 if i == 0 else -1
            doc = docs[targets[i]]
            for field in ("feedback", "adaptive"):
                self.assertGreater(doc[field]["bonus"] * sign, 0)
            report = await self.call(f"{INSIGHTS}?project={pid}&days=7")
            self.assertCountEqual(report["profile"]["positive" if i == 0 else "negative"], groups[i])
            self.assertCountEqual(report["impact"]["overall"]["all"], groups[i])
            weights = await self.call(f"{WEIGHTS}?project={pid}")
            row, = weights["sources"]
            self.assertEqual(row["projectId"], pid)
            self.assertCountEqual(row["ids"], groups[i])
            self.assertEqual(row["recommended"], 3)
            self.assertGreater(sign * row["bonus"], 0)
        for field in ("feedback", "adaptive", "semantic"):
            self.assertNotIn(field, docs[targets[2]])
        self.assertEqual((await self.call(f"{WEIGHTS}?project=0"))["sourceSamples"], 0)
        rows = (await self.call(WEIGHTS))["sources"]
        self.assertCountEqual([r["projectId"] for r in rows], [a, b])
        expected = [targets[0], targets[2], targets[1]]
        self.assertEqual([r["id"] for r in (await self.call(BOARD))["personal"]], expected)
        preview = await self.call("/api/rules?preview=true", self.rules)
        self.assertEqual([r["id"] for r in preview["items"]], expected)
        with s.db() as c:
            self.assertEqual([r["id"] for r in editor.candidate_pool(c, 1)[0]], expected)
        await self.call(ASSIGN + str(groups[1][-1]), dict(project=0))
        self.assertEqual((await self.call(f"{WEIGHTS}?project={b}"))["sources"], [])
        self.assertNotIn("adaptive", (await self.docs())[targets[1]])
        self.assertEqual((await self.docs())[targets[0]]["adaptive"], docs[targets[0]]["adaptive"])
        await self.call(ASSIGN + str(groups[1][-1]), dict(project=None))
        self.assertEqual((await self.docs())[targets[1]]["adaptive"], docs[targets[1]]["adaptive"])
        self.assertEqual(await self.call(archive), before)

    async def test_recent_feedback_limit_applies_within_each_project(self):
        await self.project("Quiet", "Atlas")
        await self.project("Busy", "Boreal")
        with s.db() as c:
            with patch.object(s, "now", return_value=YESTERDAY):
                seed = paper(c, "Thermal conductivity in diamond", "Atlas")
                s.mark_reading(c, 1, seed, "read")
            busy = [paper(c, f"Thermal conductivity {i}", "Boreal") for i in range(100)]
            c.executemany("INSERT INTO activities VALUES(1,?,'dismiss',?)", [(d, s.stamp()) for d in busy])
            own = paper(c, "Thermal conductivity in glass", "Atlas")
            other = paper(c, "Thermal conductivity in quartz", "Boreal")
        docs = await self.docs()
        self.assertGreater(docs[own]["feedback"]["bonus"], 0)
        self.assertLess(docs[other]["feedback"]["bonus"], 0)
        await self.call(f"/api/item/{seed}/unmark", {})
        self.assertNotIn("feedback", (await self.docs())[own])

    async def test_semantic_ranking_is_scoped_respects_exclusions_and_can_be_turned_off(self):
        a = await self.project("Study A", "Atlas")
        await self.project("Study B", "Boreal")
        with s.db() as c:
            rated = paper(c, "Thermal boundary conductance in quartz", "Atlas")
            s.mark_reading(c, 1, rated, "read")
            s.rate_paper(c, 1, rated, 5)
            own = paper(c, "Kapitza resistance in silicon", "Atlas")
            other = paper(c, "Kapitza resistance in diamond", "Boreal")
            excluded = paper(c, "Kapitza resistance of electrodes", "Atlas")
            preprint = paper(c, "Kapitza resistance in films", "Atlas", preprint=True)
        docs = await self.docs()
        self.assertGreater(docs[own]["semantic"]["bonus"], 0)
        self.assertTrue(docs[own]["semantic"]["reasons"])
        self.assertNotIn("semantic", docs[other])
        self.assertEqual([r["id"] for r in (await self.call(BOARD))["personal"]], [own, other])
        await self.call(OPTIONS, dict(semantic=False, explore=False))
        s.init()
        board = await self.call(BOARD)
        self.assertEqual(board["recommendations"], dict(semantic=False, explore=False))
        self.assertFalse(any("semantic" in o for o in board["items"]))
        self.assertEqual([r["id"] for r in board["personal"]], [other, own])
        self.assertEqual(board["rejected"][str(excluded)], "已排除 · electrodes")
        self.assertEqual(board["rejected"][str(preprint)], "已排除预印本")
        await self.call(OPTIONS, dict(semantic=True, explore=False))
        await self.call(ASSIGN + str(other), dict(project=a))
        self.assertGreater((await self.docs())[other]["semantic"]["bonus"], 0)
        await self.call(f"/api/reading/rating/{rated}", dict(rating=3))
        self.assertFalse(any("semantic" in o for o in (await self.docs()).values()))

    async def test_private_project_metadata_stays_out_of_model_and_archived_copies(self):
        pid = await self.project("Private Laboratory", "PrivateKey")
        with s.db() as c:
            s.save_rules(c, 1, dict(self.rules, smart_curate=True))
            seed = paper(c, "Thermal boundary conductance in quartz")
            s.mark_reading(c, 1, seed, "read")
            s.rate_paper(c, 1, seed, 5)
            own = paper(c, "Kapitza resistance in silicon")
            other = paper(c, "Kapitza resistance in diamond")
        for doc in (seed, own):
            await self.call(ASSIGN + str(doc), dict(project=pid))
        reply = s.pack(dict(picked=[dict(id=other), dict(id=own)]))
        with (patch("labbrief.llm.load_config", return_value={"model": "mock"}),
              patch("labbrief.llm.configured", return_value=True), patch("labbrief.recommendations.editor.model", return_value=reply) as model):
            editor.curate_user(1, force=True)
        model.assert_called_once()
        payload = model.call_args.args[1]
        self.assertEqual([r["id"] for r in payload["candidates"]], [own, other])
        with s.db() as c:
            selected, _ = editor.selection(c, 1)
            self.assertEqual([r["id"] for r in selected], [own, other])
            editions.record(c, 1, "daily", NOW, selected, "web")
            archive = editions.read(c, 1, NOW.date().isoformat(), "daily")
        for output in (payload, archive, await self.call("/api/week")):
            for label in ("Private Laboratory", "PrivateKey", "projectId", "projectManual", "界面热阻"):
                self.assertNotIn(label, str(output))
        await self.call(OPTIONS, dict(semantic=False, explore=False))
        with s.db() as c:
            self.assertEqual([r["id"] for r in editor.selection(c, 1)[0]], [other, own])

    async def test_reject_invalid_or_unauthorised_project_changes(self):
        pid = await self.project("Manual")
        with s.db() as c:
            doc = paper(c, "Quartz")
            clue = s.put(c, dict(type="clue", topic="paper", title="Notice"), 0, "manual")
        for url, body in [
            (PROJECTS, dict(id=0, name=" ", terms=[])),
            (PROJECTS, dict(id=0, name="x" * 41, terms=[])),
            (PROJECTS, dict(id=0, name="Title", terms=["x" * 61])),
            (PROJECTS, dict(id=0, name="Title", terms=[f"term {n}" for n in range(25)])),
            (PROJECTS, dict(id=0, name="manual", terms=["changed"])),
            (ASSIGN + str(doc), dict(project=9999)),
            (ASSIGN + str(clue), dict(project=pid)),
            (OPTIONS, dict(semantic="false", explore=True)),
        ]:
            with self.subTest(url=url, body=body):
                self.assertIn((await self.api.post(url, json=body)).status_code, (400, 404, 422))
        self.assertEqual(len((await self.call(BOARD))["projects"]), 1)
        self.assertEqual((await self.docs())[doc]["projectId"], 0)
        for url in (INSIGHTS, WEIGHTS):
            self.assertIn((await self.api.get(url + "?project=9999")).status_code, (400, 404))
        writes = [(OPTIONS, dict(semantic=False, explore=False)), (ASSIGN + str(doc), dict(project=pid)),
                  (PROJECTS, dict(id=0, name="Other", terms=[])), (f"{PROJECTS}/{pid}/remove", {})]
        for url, body in writes:
            self.assertEqual((await self.api.post(url, json=body, headers={"X-Lab": ""})).status_code, 403)
        with patch.object(s, "PERSONAL", False):
            for url, body in writes:
                self.assertEqual((await self.api.post(url, json=body)).status_code, 403)
        with s.db() as c:
            c.execute("INSERT INTO users(id,name) VALUES(2,'Other')")
            token = s.temp_token(c, 2, "session", 86400)
        self.api.cookies.clear()
        self.api.cookies.set(server.COOKIE, token)
        for url, body in writes:
            self.assertEqual((await self.api.post(url, json=body)).status_code, 403)
        self.api.cookies.clear()
        for url, body in writes:
            self.assertEqual((await self.api.post(url, json=body)).status_code, 401)
