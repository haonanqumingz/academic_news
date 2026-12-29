"""Automatic library guides use only synthetic evidence and an offline model."""

import datetime as dt
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import mobile_push as push
import server
from labbrief import store as s
from labbrief.notifications import daily_guides, mobile_review


class AutoGuideTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.at = dt.datetime(2027, 1, 5, 10, tzinfo=s.CN)
        for ctx in (
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", PERSONAL=True, DEMO=False),
            patch.dict(os.environ, LAB_MODE="personal", LAB_HOME=str(home), LAB_DESKTOP_TOKEN="offline",
                       LAB_JOBS="0", LAB_MODEL="", LAB_SEND="0", LAB_BOT="0"),
            patch.object(s, "now", return_value=self.at),
            patch.object(server, "COOKIE", "lab_personal"),
            patch("socket.getaddrinfo", side_effect=AssertionError("offline")),
            patch("socket.socket.connect", side_effect=AssertionError("offline")),
            patch.object(mobile_review, "_deepseek", side_effect=AssertionError("offline")),
            patch.object(mobile_review.llm, "chat", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        model = patch.object(mobile_review, "review", side_effect=self.review)
        self.model = model.start()
        self.addCleanup(model.stop)
        post = patch.object(push, "_post", side_effect=AssertionError("no delivery"))
        self.post = post.start()
        self.addCleanup(post.stop)
        s.init()
        with s.db() as c:
            rules = s.rules(c, 1)
            rules["topics"]["paper"].update(enabled=True, any=["phonon"], preprints=True, limit=2)
            s.save_rules(c, 1, rules)
            c.execute("UPDATE switches SET enabled=1 WHERE code IN ('paper','openalex','arxiv')")

    def tearDown(self):
        self.post.assert_not_called()
        with s.db() as c:
            for table in ("editions", "mobile_outbox", "mobile_push_history", "github_sent"):
                self.assertIsNone(c.execute("SELECT 1 FROM " + table).fetchone())

    @staticmethod
    def review(papers, **kwargs):
        return {"papers": {p["id"]: {"heading": "声子输运", "abstract_zh": "实验测量了热输运。"}
                           for p in papers}}

    def add(self, n, *, owner=0, source="openalex", **fields):
        item = dict(type="paper", title=f"Phonon transport in material {n}", date="2027-01-05",
                    doi=f"10.1234/paper{n}", journal="Public Journal", source=source,
                    evidence="论文摘要", excerpt="The experiment measured thermal transport.")
        with s.db() as c:
            return s.put(c, dict(item, **fields), owner, source)

    def status(self):
        with s.db() as c:
            return push.auto_guide_status(c)

    def guides(self):
        with s.db() as c:
            docs = s.visible(c, 1)
            push.library_guides(c, docs)
            return {doc: item["libraryGuide"] for doc, item in docs.items() if item.get("libraryGuide")}

    async def test_personal_setting_requires_session_and_explicit_boolean(self):
        path = "/api/library/auto"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://127.0.0.1:18488", headers={"X-Lab": "1"}) as api:
            self.assertNotEqual((await api.post(path, json={"enabled": True})).status_code, 200)
            self.assertEqual((await api.get("/desktop/start?token=offline")).status_code, 303)
            initial = (await api.get(path)).json()
            self.assertFalse(initial["enabled"])
            self.assertTrue({"pending", "running", "failed", "revision"} <= initial.keys())
            self.assertNotEqual((await api.post(path, json={"enabled": "true"})).status_code, 200)
            enabled = await api.post(path, json={"enabled": True})
            self.assertTrue(enabled.json()["enabled"])
            self.assertTrue((await api.get(path)).json()["enabled"])
            self.assertFalse((await api.post(path, json={"enabled": False})).json()["enabled"])
        self.model.assert_not_called()

    def test_only_new_matched_public_sources_while_enabled(self):
        self.add(1)
        push.auto_library()
        self.assertFalse(self.status()["enabled"])
        push.configure_auto_guides(True)
        self.add(1, authors="Changed metadata")
        self.add(2, title="Galaxy evolution")
        self.add(3, owner=1, source="ris")
        self.add(4)
        self.add(4, owner=1, source="ris")
        self.add(5, source="arxiv")
        read = self.add(6)
        dismissed = self.add(7)
        eligible = self.add(8)
        with s.db() as c:
            c.execute("UPDATE switches SET enabled=0 WHERE code='arxiv'")
            s.mark_reading(c, 1, read, "read")
            s.mark_reading(c, 1, dismissed, "dismiss")
        push.auto_library()
        self.model.assert_called_once()
        papers = self.model.call_args.args[0]
        self.assertEqual([p["id"] for p in papers], [eligible])
        self.assertIs(self.model.call_args.kwargs["deepseek"], True)
        self.assertIs(self.model.call_args.kwargs["public_only"], True)
        self.assertEqual(set(self.guides()), {eligible})
        push.configure_auto_guides(False)
        self.add(9)
        push.auto_library()
        push.configure_auto_guides(True)
        push.auto_library()
        self.model.assert_called_once()

    def test_batches_survive_restart_without_borrowing_the_daily_limit(self):
        push.configure_auto_guides(True)
        expected = {self.add(n) for n in range(7)}
        push.auto_library()
        self.model.assert_called_once()
        self.assertEqual(len(self.model.call_args.args[0]), 5)
        s.init()
        push.auto_library()
        push.auto_library()
        self.assertEqual(self.model.call_count, 2)
        ids = [p["id"] for call in self.model.call_args_list for p in call.args[0]]
        self.assertCountEqual(ids, expected)
        self.assertEqual(set(self.guides()), expected)
        self.assertFalse(self.status()["pending"])

    def test_identical_content_across_sources_and_dois_costs_one_translation(self):
        push.configure_auto_guides(True)
        title = "Phonon transport across interfaces"
        first = self.add(1, title=title)
        second = self.add(2, source="arxiv", title=title)
        self.assertNotEqual(first, second)
        push.auto_library()
        third = self.add(3, title=title)
        s.init()
        push.auto_library()
        self.model.assert_called_once()
        self.assertEqual(len(self.model.call_args.args[0]), 1)
        guides = self.guides()
        self.assertEqual(set(guides), {first, second, third})

    def test_legacy_guide_survives_metadata_refresh_but_not_a_new_abstract(self):
        doc = self.add(1)
        with s.db() as c:
            paper, = push._library_papers(c, s.visible(c, 1).values())
            c.execute("INSERT INTO library_guides(doc,source,note) VALUES(?,?,?)",
                      (doc, s.sha(s.pack(paper)), s.pack(dict(heading="已有译题", abstract_zh="已有译文。"))))
        push.configure_auto_guides(True)
        self.add(1, authors="New author list")
        self.add(2, title=paper["title"], journal="Another journal")
        push.auto_library()
        self.model.assert_not_called()
        self.assertEqual(self.guides()[doc]["heading"], "已有译题")
        self.add(1, excerpt="The abstract is now different.")
        self.assertNotIn(doc, self.guides())

    def test_wait_for_the_morning_window_and_the_shared_translation_lock(self):
        push.configure_auto_guides(True)
        self.add(1)
        with patch.object(s, "now", return_value=self.at.replace(hour=7, minute=59)):
            push.auto_library()
        with patch.object(s, "now", return_value=self.at.replace(hour=8, minute=0, second=5)):
            push.auto_library()
        with push._review_lock:
            push.auto_library()
        self.model.assert_not_called()
        push.auto_library()
        self.model.assert_called_once()

    def test_disabling_during_translation_discards_the_result_and_remaining_queue(self):
        push.configure_auto_guides(True)
        for i in range(6):
            self.add(i)

        def disable(papers, **kwargs):
            self.assertTrue(self.status()["running"])
            push.configure_auto_guides(False)
            return self.review(papers)

        self.model.side_effect = disable
        push.auto_library()
        self.assertFalse(self.status()["enabled"])
        self.assertFalse(self.guides())
        push.configure_auto_guides(True)
        push.auto_library()
        self.model.assert_called_once()
        self.assertFalse(self.status()["pending"])

    def test_existing_daily_and_library_notes_including_partial_are_not_rebilled(self):
        push.configure_auto_guides(True)
        first, second, third = (self.add(n) for n in range(3))
        with s.db() as c:
            docs = s.visible(c, 1)
            papers = push._library_papers(c, docs.values())
            daily_guides.save(c, "2027-01-05", papers, {first: {"heading": "仅有译题"}})
            daily_guides.save(c, None, papers, {second: {"heading": "已有导读", "abstract_zh": "中文摘要。"}})
        push.auto_library()
        self.model.assert_called_once()
        self.assertEqual([p["id"] for p in self.model.call_args.args[0]], [third])
        self.assertEqual(self.guides()[first]["heading"], "仅有译题")
        self.assertEqual(self.guides()[second]["heading"], "已有导读")

    def test_recheck_when_paper_is_dismissed_during_model_call(self):
        push.configure_auto_guides(True)
        doc = self.add(1)

        def dismiss(papers, **kwargs):
            with s.db() as c:
                c.execute("BEGIN IMMEDIATE")
                s.mark_reading(c, 1, doc, "dismiss")
            return self.review(papers)

        self.model.side_effect = dismiss
        push.auto_library()
        self.model.assert_called_once()
        with s.db() as c:
            s.mark_reading(c, 1, doc, "restore")
        self.assertNotIn(doc, self.guides())

    def test_no_automatic_retry_after_empty_result_or_interruption(self):
        push.configure_auto_guides(True)
        self.add(1)
        self.model.side_effect = None
        self.model.return_value = {}
        push.auto_library()
        s.init()
        push.auto_library()
        self.model.assert_called_once()
        self.assertTrue(self.status()["failed"])
        self.add(2)
        self.model.side_effect = InterruptedError("synthetic interruption")
        try:
            push.auto_library()
        except InterruptedError:
            pass
        self.assertEqual(self.model.call_count, 2)
        s.init()
        push.auto_library()
        self.assertEqual(self.model.call_count, 2)
        self.assertFalse(self.guides())
