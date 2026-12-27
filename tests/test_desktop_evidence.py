"""Offline checks for paper evidence and per-user enrichment."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from labbrief import store as s
from labbrief.feeds import websearch
from labbrief.recommendations import editor


class DesktopEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for ctx in (
            patch.multiple(s, DATA=home, DB=home / "team.sqlite3", DEMO=False, PERSONAL=False),
            patch.dict(os.environ, LAB_MODEL="shared"),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
            patch("labbrief.recommendations.editor.curate_user", return_value=None),
            patch("labbrief.llm.load_config", side_effect=lambda uid: {"model": "personal"} if uid == 1 else None),
            patch("labbrief.llm.configured", side_effect=lambda uid: uid == 1),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        with s.db() as c:
            c.executemany("INSERT INTO users(id,name) VALUES(?,?)", [(1, "A"), (2, "B")])
        self.paper = dict(
            type="paper", source="RIS", title="Private title", url="https://example.org/private",
            doi="10.1234/paper", excerpt="", evidence="仅题录",
        )

    def test_private_import_with_shared_model_does_not_publish_metadata_or_cache(self):
        with s.db() as c:
            c.execute("UPDATE switches SET enabled=1 WHERE code='summary'")
            doc = s.put(c, self.paper, 2, "ris")
        with (
            patch("labbrief.recommendations.editor.model_ready", return_value=True),
            patch("labbrief.recommendations.editor.model", return_value="Private review"),
            patch("labbrief.recommendations.editor.fetch_article_image", return_value="https://example.org/private-cover") as image,
            patch("labbrief.recommendations.editor.fetch_openalex_abstract", return_value="Actual abstract") as fetch,
        ):
            editor.summarize_doc(2, doc)
        fetch.assert_called_once_with(self.paper["doi"])
        with s.db() as c:
            self.assertNotIn(doc, s.visible(c, 0))
            self.assertNotIn(doc, s.visible(c, 1))
            own = s.require_doc(c, 2, doc)
            self.assertTrue(own["private"])
            self.assertEqual(own["summary"], "Private review")
            self.assertEqual(c.execute("SELECT owner FROM summaries").fetchone()[0], 2)
            # A later public import of the same DOI must not inherit any private fields.
            public = dict(self.paper, title="Public title", url="https://example.org/public")
            self.assertEqual(s.put(c, public, 0, "journal"), doc)
            for uid in (0, 1):
                view = s.require_doc(c, uid, doc)
                self.assertEqual(view["title"], "Public title")
                self.assertNotIn(self.paper["url"], s.pack(view))
                self.assertFalse(view["summary"])
        image.assert_not_called()

    def test_search_snippets_remain_candidates_but_cannot_ground_reviews(self):
        row = dict(title="Journal hit", url="https://nature.com/articles/hit", content="snippet " * 40)
        hit = websearch._normalize_result(row, "tavily")
        self.assertEqual(hit["evidence"], "联网检索")
        with s.db() as c:
            doc = s.put(c, hit, 1, "websearch")
            pool, _ = editor.candidate_pool(c, 1)
            self.assertIn(doc, [item["id"] for item in pool])
        with patch("labbrief.recommendations.editor.model") as model, patch("labbrief.recommendations.editor.fetch_openalex_abstract") as fetch:
            with self.assertRaises(ValueError):
                editor.summarize(hit, uid=1)
            with self.assertRaises(ValueError):
                editor.summarize_doc(1, doc)
            self.assertEqual(editor.enrich_user(1), 0)
            fetch.assert_not_called()
            model.assert_not_called()

    def test_search_doi_uses_only_openalex_in_personal_batch(self):
        hit = dict(self.paper, source="联网检索 · BOCHA", evidence="联网检索", excerpt="Search snippet")
        with s.db() as c:
            doc = s.put(c, hit, 1, "websearch")
        with (
            patch("labbrief.recommendations.editor.fetch_openalex_abstract", return_value="") as fetch,
            patch("labbrief.recommendations.editor.model", return_value='{"headline":"Title","summary":"Review"}') as model,
            patch("labbrief.recommendations.editor.fetch_article_image", return_value="https://example.org/private-cover") as image,
        ):
            self.assertEqual(editor.enrich_user(1), 0)
            model.assert_not_called()
            fetch.return_value = "Actual abstract"
            self.assertEqual(editor.enrich_user(1), 1)
            self.assertEqual(model.call_args.args[1]["excerpt"], "Actual abstract")
            image.assert_not_called()
        with s.db() as c:
            self.assertNotIn(doc, s.visible(c, 0))
            self.assertNotIn(doc, s.visible(c, 2))
            self.assertEqual(s.require_doc(c, 1, doc)["summary"], "Review")

    def test_legacy_long_search_snippet_is_not_a_verified_abstract(self):
        old = dict(self.paper, source="联网检索 · TAVILY", evidence="论文摘要", excerpt="snippet " * 40)
        with s.db() as c:
            doc = s.put(c, old, 1, "websearch")
        with (
            patch("labbrief.recommendations.editor.fetch_article_image", return_value=""),
            patch("labbrief.recommendations.editor.fetch_openalex_abstract", return_value="") as fetch,
            patch("labbrief.recommendations.editor.model", return_value="Unverified") as model,
        ):
            with self.assertRaises(ValueError):
                editor.summarize_doc(1, doc)
            fetch.assert_called_once_with(self.paper["doi"])
            model.assert_not_called()

    def test_public_openalex_abstract_remains_shared_but_personal_review_is_private(self):
        with s.db() as c:
            doc = s.put(c, self.paper, 0, "journal")
        with (
            patch("labbrief.recommendations.editor.fetch_openalex_abstract", return_value="Actual abstract"),
            patch("labbrief.recommendations.editor.fetch_article_image", return_value=""),
            patch("labbrief.recommendations.editor.model", return_value='{"headline":"Title","summary":"Review"}'),
        ):
            editor.summarize_doc(1, doc)
        with s.db() as c:
            self.assertEqual(s.require_doc(c, 0, doc)["excerpt"], "Actual abstract")
            self.assertEqual(s.require_doc(c, 1, doc)["summary"], "Review")
            self.assertFalse(s.require_doc(c, 2, doc)["summary"])
