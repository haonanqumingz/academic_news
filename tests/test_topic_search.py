"""Offline checks for explicitly opted-in, interdisciplinary keyword feeds."""

import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from labbrief import store as s
from labbrief.feeds import sources, topic_plan
from labbrief.recommendations import semantic


def page(*rows):
    return json.dumps({"results": rows}).encode()


class TopicSearchTest(unittest.TestCase):
    def setUp(self):
        for ctx in (
            patch.dict(os.environ, LAB_MODE="personal", LAB_MODEL="private-setting"),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_bilingual_rotation_covers_all_topics_and_known_translations(self):
        words = ["气候变化", "城市设计", "machine learning", "X" * 81, "https://example.org"]
        words += [f"topic{i}" for i in range(43)]
        day = dt.date(2026, 1, 1)
        first = topic_plan.preview(words, bilingual=True, day=day)
        self.assertEqual(first["batches"], 3)
        covered, added = set(), set()
        for n in range(first["batches"]):
            date = day + dt.timedelta(days=n)
            plan = topic_plan.preview(words, bilingual=True, day=date)
            terms = topic_plan.phrases(words, bilingual=True, day=date)
            self.assertEqual(terms, plan["terms"])
            self.assertEqual(len(terms), 18)
            self.assertLessEqual(len(plan["queries"]["openalex"]), 3)
            covered.update(terms)
            added.update(plan["added"])
            with patch.object(sources, "fetch", return_value=page()) as fetch:
                sources.read_source("openalex", terms=terms)
            params = [parse_qs(urlsplit(call.args[0]).query) for call in fetch.call_args_list]
            self.assertEqual([row["search.title_and_abstract"][0] for row in params],
                             plan["queries"]["openalex"])
            self.assertFalse(any("issn" in row["filter"][0] for row in params))
        self.assertEqual(added, {"climate change", "urban design", "机器学习"})
        self.assertEqual(covered, set(words[:3] + words[5:]) | added)
        self.assertEqual(first["total"], len(covered))
        self.assertEqual(topic_plan.phrases(["未知专用术语"], bilingual=True), ["未知专用术语"])
        self.assertEqual(semantic.subscription_scores({"title": "Urban design"}, ["城市设计"]), {"城市设计": 2})

    def test_fresh_library_and_upgraded_bilingual_scope(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
            s, PERSONAL=True, DEMO=False, DATA=Path(tmp), DB=Path(tmp) / "personal.sqlite3"
        ):
            s.init()
            with s.db() as c:
                prefs = s.rules(c, 1)
                self.assertEqual(prefs["search_mode"], "bilingual")
                self.assertEqual(s.search_phrases(c), [])
                self.assertFalse(s.collection_sources(c))
                terms = [f"topic{i}" for i in range(46)]
                prefs["topics"]["paper"]["any"] = terms
                # Simulate a 1.5 profile created before daily rotation was disclosed.
                c.execute("UPDATE prefs SET value=? WHERE uid=1", (s.pack(prefs),))
            s.init()
            with s.db() as c:
                self.assertEqual(s.rules(c, 1)["query_terms"], terms[:18])
                self.assertEqual(s.search_phrases(c), terms[:18])
                c.execute("DELETE FROM switches WHERE code='topic_search'")
                s.save_rules(c, 1, prefs)
            s.init()
            with s.db() as c:
                self.assertEqual(s.rules(c, 1), prefs)
                self.assertEqual(s.search_phrases(c), topic_plan.preview(terms, bilingual=True)["terms"])
                self.assertEqual(s.source_catalog(c)["openalex"][0], "OpenAlex")
                self.assertIn("npj", s.source_catalog(c))

    def test_search_hits_require_returned_query_and_literal_evidence(self):
        words = ["urban design", "climate", "NEP", "stars", "galaxy", "birds", "rainfall"]
        obj = dict(title="Urban design, rainfall and Neptune", doi="10.1234/example")
        with patch.object(sources, "fetch", side_effect=[page(obj), page()]):
            item, = sources.read_source("openalex", terms=words)
        self.assertEqual(item["searchHits"], ["urban design"])
        with patch.object(sources, "fetch", side_effect=[page(obj), page(obj)]):
            item, = sources.read_source("openalex", terms=words)
        self.assertEqual(item["searchHits"], ["urban design", "rainfall"])
        with patch.object(sources, "fetch", return_value=page(obj)):
            item, = sources.read_source("openalex", terms=["Nept", "urban planning"])
        self.assertNotIn("searchHits", item)

    def test_only_explicit_safe_terms(self):
        words = ["  urban   design ", "Urban Design", "宏观经济", "Ｃ＋＋", "Si/SiC", "β-decay"]
        self.assertEqual(
            sources.topic_terms(words),
            ["urban design", "宏观经济", "C++", "Si/SiC", "β-decay"],
        )
        bad = ["", None, " \\server\\home", "D:/secret", "https://example.org", "a@example.org",
               "www.example.org", "sk-notarealkey", "a\nb", 'x" OR cat:cs.AI', "?", "x" * 81]
        with patch.object(sources, "fetch") as fetch:
            for terms in ([], bad, {"profile": "do not submit"}, "a full profile"):
                for code in sources.TOPIC_NAMES:
                    self.assertEqual(sources.read_source(code, terms=terms), [])
            fetch.assert_not_called()

    def test_openalex_all_disciplines_and_generic_attribution(self):
        paper = {"title": "Urban design", "doi": "https://doi.org/10.1234/test",
                 "primary_location": {"source": {"display_name": "Urban Studies"}}}
        with patch.object(sources, "fetch", return_value=page(
            paper, dict(paper, title="Correction to Urban design"),
            dict(paper, title="Withdrawn", is_retracted=True),
        )) as fetch:
            item, = sources.read_source("openalex", terms=["urban design", "宏观经济"])
        target = urlsplit(fetch.call_args.args[0])
        self.assertEqual(target.netloc, "api.openalex.org")
        params = parse_qs(target.query)
        self.assertEqual(params["search.title_and_abstract"], ['"urban design" OR "宏观经济"'])
        self.assertNotIn("issn", params["filter"][0])
        self.assertIn("is_retracted:false", params["filter"][0])
        self.assertEqual(item["source"], "OpenAlex")
        self.assertEqual(item["journal"], "Urban Studies")
        self.assertFalse(item["preprint"])
        self.assertIn("材料", sources.SOURCES["openalex"][0])

    def test_arxiv_all_categories_and_version_deduplication(self):
        body = b"""<feed>
        <entry><title>Galaxy</title><id>https://arxiv.org/abs/2601.10221v1</id></entry>
        <entry><title>Galaxy</title><id>https://arxiv.org/abs/2601.10221v2</id><summary>Stars</summary></entry>
        </feed>"""
        with patch.object(sources, "_request_arxiv", return_value=body) as request:
            item, = sources.read_source("arxiv", terms=["galaxy groups", "星系"])
        target = urlsplit(request.call_args.args[0])
        self.assertEqual(target.netloc, "export.arxiv.org")
        params = parse_qs(target.query)
        self.assertEqual(params["search_query"], ['all:"galaxy groups" OR all:"星系"'])
        self.assertEqual((item["source"], item["preprint"], item["excerpt"]), ("arXiv", True, "Stars"))

    def test_bounded_batches_and_empty_results(self):
        words = [f"topic{i}" for i in range(24)]
        for code, data, limit, key, field in [
            ("arxiv", b"<feed/>", 40, "max_results", "search_query"),
            ("openalex", page(), 30, "per_page", "search.title_and_abstract"),
        ]:
            with self.subTest(code=code), patch.object(sources, "fetch", return_value=data) as fetch, \
                    patch.object(sources.time, "sleep"), patch.object(sources, "_next_arxiv_request", 0):
                self.assertEqual(sources.read_source(code, terms=words), [])
                params = [parse_qs(urlsplit(call.args[0]).query) for call in fetch.call_args_list]
                self.assertEqual(len(params), 3)
                self.assertEqual(sum(int(row[key][0]) for row in params), limit)
                for row in params:
                    self.assertEqual(row[field][0].count(" OR "), 5)
                self.assertIn('"topic17"', params[-1][field][0])
                self.assertNotIn('"topic18"', params[-1][field][0])

    def test_partial_errors_do_not_leak_terms_or_revert_to_fixed_queries(self):
        response = requests.Response()
        response.status_code = 429
        limited = requests.HTTPError("https://api.openalex.org/works?private-query", response=response)
        terms = ["private-query"] + [f"topic{i}" for i in range(15)]
        with patch.object(sources, "fetch", side_effect=[
            page({"title": "Urban design", "doi": "10.1234/example"}), limited,
        ]) as fetch:
            items = sources.read_source("openalex", terms=terms)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(len(items), 1)
        self.assertIn("HTTP 429", items.warning)
        self.assertNotIn("private-query", items.warning)
        with patch.object(sources, "fetch", side_effect=limited), self.assertRaises(requests.HTTPError) as ctx:
            sources.read_source("openalex", terms=terms)
        self.assertNotIn("private-query", str(ctx.exception))

    def test_provider_errors_are_not_zero_results(self):
        error = b"<feed><entry><id>https://arxiv.org/api/errors#bad</id><title>Error</title></entry></feed>"
        with patch.object(sources, "_request_arxiv", return_value=error), self.assertRaises(ValueError):
            sources.read_source("arxiv", terms=["astronomy"])
        with patch.object(sources, "fetch", return_value=b"{}"), self.assertRaises(ValueError):
            sources.read_source("openalex", terms=["astronomy"])

    def test_no_redirects_for_explicit_terms(self):
        response = requests.Response()
        response.status_code = 302
        response.headers["Location"] = "https://example.org"
        response._content_consumed = True
        with patch.object(sources.requests, "get", return_value=response) as get, self.assertRaises(ValueError):
            sources.read_source("openalex", terms=["urban design"])
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
