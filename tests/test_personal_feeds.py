"""Offline coverage of public, fixed queries and partial feed ingestion."""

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
from labbrief.feeds import sources
from labbrief.recommendations import editor


def article(number, abstract=True):
    return dict(
        title=f"Paper {number}",
        doi=f"https://doi.org/10.1234/test{number}",
        publication_date=f"2026-01-{number % 28 + 1:02}",
        abstract_inverted_index={"Heat": [0], "transport": [1]} if abstract else None,
    )


def page(*rows, timed_out=False):
    return json.dumps({"results": rows, "meta": {"timed_out": timed_out}}).encode()


def atom(*identifiers):
    entries = "".join(
        f"<entry><title>Paper</title><id>http://arxiv.org/abs/{i}</id>"
        "<published>2026-01-04T14:00:00Z</published><summary>Heat transport</summary></entry>"
        for i in identifiers
    )
    return f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()


class PersonalFeedsTest(unittest.TestCase):
    def setUp(self):
        for ctx in (
            patch.dict(os.environ, LAB_MODE="personal", LAB_MODEL="private-setting"),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_openalex_topic_budgets_and_public_queries(self):
        calls = []

        def search(endpoint):
            target = urlsplit(endpoint)
            self.assertEqual((target.scheme, target.netloc), ("https", "api.openalex.org"))
            self.assertEqual(target.path, "/works")
            self.assertNotIn("private-setting", endpoint)
            calls.append(parse_qs(target.query))
            base = len(calls) * 100
            return page(*(article(base + i) for i in range(40)))

        with patch.object(sources, "fetch", side_effect=search):
            items = sources.read_source("openalex")
        self.assertEqual(len(calls), 5)
        self.assertEqual(sum(int(q["per_page"][0]) for q in calls), 30)
        self.assertEqual(len(items), 30)
        self.assertEqual({int(r["title"].split()[1]) // 100 for r in items}, set(range(1, 6)))
        self.assertEqual([r["date"] for r in items], sorted((r["date"] for r in items), reverse=True))
        today = dt.datetime.now(sources.CN).date()
        for q in calls:
            filters = q["filter"][0]
            words = q["search.title_and_abstract"][0].split()
            self.assertLessEqual(sum(words.count(op) for op in ("AND", "OR", "NOT")), 5)
            for expected in (
                f"from_publication_date:{today - dt.timedelta(days=14)}", f"to_publication_date:{today}",
                "has_abstract:true", "is_retracted:false", "type:article|review",
                "0018-9383", "0003-6951",
            ):
                self.assertIn(expected, filters)
            self.assertEqual(q["sort"], ["publication_date:desc"])
        self.assert_topics([q["search.title_and_abstract"][0] for q in calls])

    def assert_topics(self, queries):
        joined = " ".join(queries)
        for phrase in (
            "thermal boundary conductance", "thermal boundary resistance", "silicon carbide", "SiC",
            "phonon transport", "self-heating", "electrothermal", "MOSFET", "interatomic potential",
            "molecular dynamics", "density functional",
        ):
            self.assertIn(phrase, joined)
        methods = [q for q in queries if "interatomic potential" in q]
        self.assertTrue(any("thermal boundary" not in q for q in methods))

    def test_arxiv_serial_queries_and_version_deduplication(self):
        calls, starts = [], []
        clock = [200.0]

        def search(endpoint):
            target = urlsplit(endpoint)
            self.assertEqual(target.netloc, "export.arxiv.org")
            self.assertNotIn("private-setting", endpoint)
            calls.append(parse_qs(target.query))
            starts.append(clock[0])
            return atom(f"2601.10000v{len(calls)}", f"2601.1000{len(calls)}")

        def advance(delay):
            clock[0] += delay

        with (
            patch.object(sources, "fetch", side_effect=search),
            patch.object(sources, "_next_arxiv_request", 0.0),
            patch.object(sources.time, "monotonic", side_effect=lambda: clock[0]),
            patch.object(sources.time, "sleep", side_effect=advance),
        ):
            items = sources.read_source("arxiv")
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(b - a >= 3 for a, b in zip(starts, starts[1:])))
        self.assertEqual(sum(int(q["max_results"][0]) for q in calls), 40)
        self.assert_topics([q["search_query"][0] for q in calls])
        self.assertEqual(len(items), 4)
        for item in items:
            self.assertTrue(item["preprint"])
            self.assertTrue(item["url"].startswith("https://arxiv.org/abs/"))

    def test_sparse_groups_and_duplicate_doi_keep_abstract(self):
        retracted = dict(article(2), is_retracted=True)
        pages = [page(), page(article(1, False)), page(article(1)), page(retracted), page()]
        with patch.object(sources, "fetch", side_effect=pages):
            items = sources.read_source("openalex")
        self.assertFalse(getattr(items, "warning", None))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["excerpt"], "Heat transport")

    def test_partial_results_and_health_keep_last_complete_refresh(self):
        pages = [
            requests.Timeout("PRIVATE"), page(article(1)), page(article(2), timed_out=True),
            b"not json", page(),
        ]
        with patch.object(sources, "fetch", side_effect=pages):
            items = sources.read_source("openalex")
        self.assertEqual(len(items), 2)
        self.assertIn("部分", items.warning)
        self.assertIn("超时", items.warning)
        self.assertNotIn("PRIVATE", items.warning)
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
            s, PERSONAL=True, DEMO=False, DATA=Path(tmp), DB=Path(tmp) / "personal.sqlite3",
        ):
            s.init()
            with s.db() as c:
                c.execute("INSERT INTO health VALUES('openalex','before','before',1,NULL)")
            editor.ingest("openalex", items)
            with s.db() as c:
                query = "SELECT success,count,error FROM health WHERE code='openalex'"
                row = c.execute(query).fetchone()
                self.assertEqual(tuple(row), ("before", 2, items.warning))
                self.assertEqual(c.execute("SELECT COUNT(*) FROM evidence").fetchone()[0], 2)
            editor.ingest("openalex", list(items))
            with s.db() as c:
                row = c.execute(query).fetchone()
                self.assertNotEqual(row["success"], "before")
                self.assertIsNone(row["error"])

    def test_rate_limit_stops_subsequent_queries(self):
        response = requests.Response()
        response.status_code = 429
        limited = requests.HTTPError(response=response)
        with patch.object(sources, "fetch", side_effect=[page(article(1)), limited]) as fetch:
            items = sources.read_source("openalex")
            self.assertIn("HTTP 429", items.warning)
            self.assertEqual(fetch.call_count, 2)
        with patch.object(sources, "fetch", side_effect=limited) as fetch:
            with self.assertRaises(requests.HTTPError):
                sources.read_source("openalex")
            fetch.assert_called_once()

    def test_all_failures_and_atom_errors_cannot_be_papers(self):
        with patch.object(sources, "fetch", side_effect=requests.Timeout()):
            with self.assertRaises(requests.Timeout):
                sources.read_source("openalex")
        error = (
            b"<feed><entry><id>http://arxiv.org/api/errors#bad</id><title>Error</title></entry></feed>"
        )
        with self.assertRaises(ValueError):
            list(sources.arxiv_feed(error, "arXiv", "paper"))

    def test_invalid_responses_are_distinct_from_empty_groups(self):
        pages = [b"{}", page(), page(article(1)), page(), page()]
        with patch.object(sources, "fetch", side_effect=pages):
            items = sources.read_source("openalex")
        self.assertEqual(len(items), 1)
        self.assertIn("ValueError", items.warning)
        with (
            patch.object(sources, "fetch", side_effect=[b"<html/>", atom(), atom("2601.01001")]),
            patch.object(sources, "_next_arxiv_request", 0.0),
            patch.object(sources.time, "sleep"),
        ):
            items = sources.read_source("arxiv")
        self.assertEqual(len(items), 1)
        self.assertIn("ValueError", items.warning)

    def test_team_still_uses_one_query_per_source(self):
        with (
            patch.dict(os.environ, LAB_MODE="team"),
            patch.object(sources, "fetch", side_effect=[atom("2601.12345"), page(article(2))]) as fetch,
        ):
            sources.read_source("arxiv")
            sources.read_source("openalex")
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(fetch.call_args_list[0].args[0], sources.ARXIV_ENDPOINT)
        self.assertIn("search=machine+learning", fetch.call_args_list[1].args[0])

    def test_nature_rss_fallback_uses_the_selected_journal_and_recent_papers(self):
        today = dt.datetime.now(sources.CN).date()
        for code, issn in (("npj", "2057-3960"), ("nmat", "1476-1122")):
            with self.subTest(code=code):
                row = dict(article(1), publication_date=str(today),
                           primary_location={"source": {"issn": [issn]}})
                response = page(
                    row, dict(row, primary_location={"source": {"issn": ["wrong"]}}),
                    dict(row, publication_date=str(today - dt.timedelta(days=31))),
                    dict(row, is_retracted=True), dict(row, abstract_inverted_index={}),
                )
                failure = requests.HTTPError("HTTP 503") if code == "npj" else b"<html/>"
                with patch.object(sources, "fetch", side_effect=[failure, response]) as fetch:
                    items = sources.read_source(code)
                self.assertEqual(fetch.call_count, 2)
                target = urlsplit(fetch.call_args.args[0])
                self.assertEqual(target.netloc, "api.openalex.org")
                filters = parse_qs(target.query)["filter"][0]
                self.assertIn("primary_location.source.issn:" + issn, filters)
                self.assertIn("has_abstract:true", filters)
                self.assertIn("from_publication_date:" + str(today - dt.timedelta(days=30)), filters)
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["journal"], sources.SOURCES[code][0])
                self.assertEqual(items[0]["evidence"], "论文摘要")
                self.assertEqual(items[0]["abstract_source"], "OpenAlex")
                self.assertIn("OpenAlex", items[0]["source"])

    def test_failed_journal_and_fallback_are_not_a_success(self):
        with patch.object(sources, "fetch", side_effect=[requests.Timeout(), page()]) as fetch:
            with self.assertRaises(ValueError):
                sources.read_source("nmat")
            self.assertEqual(fetch.call_count, 2)
        with patch.dict(os.environ, LAB_MODE="team"), patch.object(
            sources, "fetch", side_effect=requests.Timeout()
        ) as fetch:
            with self.assertRaises(requests.Timeout):
                sources.read_source("npj")
            fetch.assert_called_once()

    def test_crossref_timeout_uses_the_same_journal_and_checks_issn(self):
        today = dt.datetime.now(sources.CN).date()
        article_row = dict(article(1), publication_date=str(today),
                           primary_location={"source": {"issn": ["1549-9618"]}})
        with patch.object(sources, "request_crossref", side_effect=requests.Timeout()), patch.object(
                sources, "fetch", return_value=page(article_row)) as fetch:
            row, = sources.read_source("jctc")
        self.assertIn("1549-9618", fetch.call_args.args[0])
        self.assertEqual(row["abstract_source"], "OpenAlex")

    def test_public_doi_batch_enriches_only_matching_unretracted_missing_abstracts(self):
        rows = [
            {"ISSN": ["1549-9618"], "type": "journal-article", "title": [f"Paper {n}"],
             "DOI": f"10.1234/test{n}"} for n in range(1, 7)
        ]
        rows[0]["abstract"] = "Existing abstract"
        response = page(
            article(1), dict(article(2), doi="https://doi.org/10.1234/TEST2"),
            dict(article(3), is_retracted=True), dict(article(4), title="Different paper"),
            article(5, False), article(99), dict(article(6), doi="10.1234/test6/other"),
        )
        with (patch.object(sources, "request_crossref", return_value={"items": rows}),
              patch.object(sources, "fetch", return_value=response) as fetch):
            items = sources.read_source("jctc")
        fetch.assert_called_once()
        target = urlsplit(fetch.call_args.args[0])
        self.assertEqual(target.netloc, "api.openalex.org")
        self.assertEqual(fetch.call_args.kwargs["timeout"], (3, 7))
        filters = parse_qs(target.query)["filter"][0]
        self.assertEqual(filters, "doi:" + "|".join(r["DOI"] for r in rows[1:]))
        self.assertEqual(items[0]["excerpt"], "Existing abstract")
        self.assertEqual(items[1]["excerpt"], "Heat transport")
        self.assertEqual(items[1]["evidence"], "论文摘要")
        self.assertEqual(items[1]["abstract_source"], "OpenAlex")
        self.assertTrue(all(item["evidence"] == "仅题录" for item in items[2:]))

    def test_optional_failure_preserves_public_description_and_skips_untrusted_records(self):
        xml = b"""<rss><channel><item><title>Paper 2</title><link>https://doi.org/10.1234/test2</link>
            <description>Public description</description></item></channel></rss>"""
        for failure in (requests.Timeout(), b"not JSON", b"{}"):
            with patch.object(sources, "fetch", side_effect=[xml, failure]) as fetch:
                item, = sources.read_source("prl")
                self.assertEqual(item["evidence"], "订阅描述")
                self.assertEqual(item["excerpt"], "Public description")
                self.assertEqual(fetch.call_count, 2)
        with patch.object(sources, "fetch") as fetch:
            sources._complete_abstracts([
                dict(item, private=True), dict(item, has_private=True), dict(item, type="clue"),
                dict(item, doi="10.1234/test2|private"), dict(item, evidence="论文摘要"),
            ])
            fetch.assert_not_called()
