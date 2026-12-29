"""Offline personal API checks for topic search and user-selected Crossref journals."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx

import mobile_push
import server
from labbrief import store as s
from labbrief.feeds import journals, sources


JOURNAL = {"name": "Urban Transport Studies", "issn": "1234-5679", "publisher": "Example"}
CODE = "journal-" + JOURNAL["issn"]


class JournalSubscriptions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.at = s.now().replace(hour=9, minute=5, second=0, microsecond=0)
        for ctx in (
            patch.dict(os.environ, LAB_MODE="personal", LAB_HOME=str(home), LAB_DESKTOP_TOKEN="offline",
                       LAB_WEB_CATCHUP="1", LAB_JOBS="0", LAB_BOT="0", LAB_SEND="0"),
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True),
            patch.object(s, "now", return_value=self.at),
            patch.object(mobile_push, "_preferences", return_value=("", False, "links")),
            patch("labbrief.llm.load_config", return_value=None),
            patch("requests.sessions.Session.send", side_effect=AssertionError("offline")),
            patch("socket.socket.connect", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        self.api = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1:18780",
            headers={"X-Lab": "1"},
        )
        self.addAsyncCleanup(self.api.aclose)
        self.assertEqual((await self.api.get("/desktop/start?token=offline")).status_code, 303)

    async def follow(self, issn=JOURNAL["issn"]):
        reply = await self.api.post("/api/journals/follow", json={"issn": issn})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json(), {"code": CODE, "name": JOURNAL["name"]})

    async def test_search_source_switches_only_change_on_save(self):
        rules = (await self.api.get("/api/dashboard")).json()["rules"]
        rules["topics"]["paper"]["any"] = ["urban mobility"]
        rules["search_sources"] = ["openalex"]
        self.assertEqual((await self.api.post("/api/rules?preview=true", json=rules)).status_code, 200)
        with s.db() as c:
            self.assertTrue(s.enabled(c, "arxiv"))
            self.assertEqual(s.collection_sources(c), {})
        self.assertEqual((await self.api.post("/api/rules", json=rules)).status_code, 200)
        s.init()
        with s.db() as c:
            self.assertFalse(s.enabled(c, "arxiv"))
            self.assertTrue(s.enabled(c, "openalex"))
            self.assertNotIn("search_sources", s.rules(c, 1))
        with patch.object(server.editor, "read_source", return_value=[]) as read:
            self.assertEqual((await self.api.post("/api/admin/refresh")).status_code, 200)
            read.assert_called_once_with("openalex", terms=["urban mobility"])
            rules["search_sources"] = []
            self.assertEqual((await self.api.post("/api/rules", json=rules)).status_code, 200)
            self.assertEqual((await self.api.post("/api/admin/refresh")).status_code, 200)
            read.assert_called_once()

    async def test_journal_discovery_is_explicit_and_local_to_each_library(self):
        registry = {"title": JOURNAL["name"], "publisher": JOURNAL["publisher"], "ISSN": [JOURNAL["issn"]]}
        with patch.object(sources, "request_crossref", return_value={"items": [registry]}) as lookup:
            reply = await self.api.post("/api/journals/search", json={"query": "urban transport"})
            self.assertEqual(reply.json(), {"items": [JOURNAL]})
            self.assertEqual(parse_qs(urlsplit(lookup.call_args.args[0]).query)["query"], ["urban transport"])
        with s.db() as c:
            self.assertNotIn(CODE, s.source_catalog(c))
        with patch.object(journals, "verify", side_effect=ValueError("找不到期刊")):
            response = await self.api.post("/api/journals/follow", json={"issn": JOURNAL["issn"]})
            self.assertEqual(response.status_code, 400)
        with s.db() as c:
            self.assertNotIn(CODE, s.modules(c))
        with patch.object(journals, "verify", return_value=JOURNAL) as verify:
            await self.follow("2049-3630")
            verify.assert_called_once_with("2049-3630")
            await self.follow()
        s.init()
        with s.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM journal_subscriptions").fetchone()[0], 1)
            self.assertEqual(set(s.collection_sources(c)), {CODE})
        with patch.object(s, "DB", s.DATA / "other.sqlite3"):
            s.init()
            with s.db() as c:
                self.assertNotIn(CODE, s.modules(c))
                self.assertNotIn(CODE, s.source_catalog(c))
        self.assertNotIn(CODE, s.SOURCES)

    async def test_journal_sync_makes_public_edition_and_stop_keeps_history(self):
        with patch.object(journals, "verify", return_value=JOURNAL):
            await self.follow()
        work = {"title": ["Urban mobility and cycling"], "DOI": "10.1234/bicycles", "type": "journal-article",
                "ISSN": [JOURNAL["issn"]], "abstract": "We compared cycling trips.",
                "published": {"date-parts": [[self.at.year, self.at.month, self.at.day]]}}
        with patch.object(sources, "request_crossref", return_value={"items": [work]}) as fetch:
            self.assertEqual((await self.api.post("/api/admin/refresh?code=" + CODE)).status_code, 200)
            fetch.assert_called_once()
            self.assertEqual(urlsplit(fetch.call_args.args[0]).path, "/journals/1234-5679/works")
        day = self.at.date().isoformat()
        with s.db() as c:
            paper, = mobile_push._papers(c, day, "offline")
            self.assertEqual(paper["link"], "https://doi.org/10.1234/bicycles")
            self.assertEqual(paper["journal"], JOURNAL["name"])
            self.assertEqual(paper["abstract"], work["abstract"])
            self.assertFalse(c.execute("SELECT 1 FROM mobile_push_history").fetchone())
        self.assertEqual((await self.api.post(f"/api/admin/switch/{CODE}?on=false")).status_code, 200)
        s.init()
        with patch.object(journals, "read_journal") as fetch:
            self.assertEqual((await self.api.post("/api/admin/refresh")).status_code, 200)
            fetch.assert_not_called()
        view = (await self.api.get("/api/dashboard")).json()
        self.assertFalse(view["modules"][CODE])
        self.assertEqual(view["items"][0]["title"], work["title"][0])
        self.assertEqual(view["today"]["entries"][0]["id"], paper["id"])
        with patch.object(journals, "verify", return_value=JOURNAL):
            await self.follow()
        with s.db() as c:
            self.assertEqual(set(s.collection_sources(c)), {CODE})
            self.assertEqual(len(s.visible(c, 1)), 1)

    async def test_unfollow_removes_only_feed_and_keeps_history_and_topic_search(self):
        with patch.object(journals, "verify", return_value=JOURNAL):
            await self.follow()
        with s.db() as c:
            rules = s.rules(c, 1)
            rules["topics"]["paper"]["any"] = ["urban mobility"]
            s.save_rules(c, 1, rules)
            before = s.search_phrases(c)
            self.assertIn("openalex", s.collection_sources(c))
            self.assertIn(CODE, s.collection_sources(c))
            doc = s.put(c, dict(title="Cycling trips", type="paper", topic="paper",
                                source=JOURNAL["name"], doi="10.1234/bicycles"), 0, CODE)
            c.execute("INSERT INTO activities VALUES(1,?,'read',?)", (doc, s.stamp()))
            c.execute("INSERT INTO health VALUES(?,?,?,1,NULL)", (CODE, s.stamp(), s.stamp()))
        with patch.object(journals, "lookup", return_value=[dict(JOURNAL)]):
            reply = await self.api.post("/api/journals/search", json={"query": JOURNAL["issn"]})
            self.assertEqual(reply.json()["items"][0]["code"], CODE)
        for value, status in (("1234-5678", 400), ("0031-9007", 400), ("12345679", 200)):
            response = await self.api.post("/api/journals/unfollow", json={"issn": value})
            self.assertEqual(response.status_code, status)
        s.init()
        with s.db() as c:
            self.assertEqual(before, s.search_phrases(c))
            self.assertEqual(s.rules(c, 1), rules)
            self.assertNotIn(CODE, s.modules(c))
            self.assertNotIn(CODE, s.source_catalog(c))
            self.assertIsNone(c.execute("SELECT 1 FROM health WHERE code=?", (CODE,)).fetchone())
            self.assertIn("read", s.visible(c, 1)[doc]["activity"])
        with patch.object(journals, "verify", return_value=JOURNAL):
            await self.follow()
        with s.db() as c:
            self.assertIn(CODE, s.collection_sources(c))
            self.assertIn("read", s.visible(c, 1)[doc]["activity"])

    async def test_old_profile_reuses_existing_issn_without_another_feed(self):
        with s.db() as c:
            c.execute("DELETE FROM switches WHERE code='topic_search'")
        for code, issn in (("prl", "0031-9007"), ("prb", "2469-9950")):
            with patch.object(journals, "verify", return_value={"name": "Registry name", "issn": issn}):
                reply = await self.api.post("/api/journals/follow", json={"issn": issn})
                self.assertEqual(reply.json()["code"], code)
                self.assertEqual((await self.api.post("/api/journals/unfollow", json={"issn": issn})).status_code, 400)
            with s.db() as c:
                self.assertTrue(s.enabled(c, code))
                self.assertNotIn("journal-" + issn, s.source_catalog(c))

    async def test_team_account_cannot_use_personal_journal_endpoints(self):
        with patch.object(s, "PERSONAL", False), patch.object(sources, "request_crossref") as fetch:
            for action, data in (("search", {"query": "urban transport"}), ("follow", {"issn": JOURNAL["issn"]}),
                                 ("unfollow", {"issn": JOURNAL["issn"]})):
                reply = await self.api.post("/api/journals/" + action, json=data)
                self.assertEqual(reply.status_code, 403)
            fetch.assert_not_called()
