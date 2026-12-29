"""Offline Crossref catalog and journal ingestion checks."""

import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from labbrief.feeds import journals, sources


PRL = {
    "title": "Physical Review Letters",
    "publisher": "American Physical Society",
    "ISSN": ["1079-7114", "0031-9007"],
    "issn-type": [
        {"type": "electronic", "value": "1079-7114"},
        {"type": "print", "value": "0031-9007"},
    ],
}
EXPECTED = {"name": PRL["title"], "issn": "0031-9007", "publisher": PRL["publisher"]}


class JournalLookupTest(unittest.TestCase):
    def setUp(self):
        for ctx in (
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
            patch.object(sources, "request_crossref"),
        ):
            self.request = ctx.start()
            self.addCleanup(ctx.stop)

    def test_checksum_and_typography(self):
        for code in (" 00319007 ", "0031-9007", "ISSN 0031-9007", "００３１－９００７"):
            self.assertEqual(journals.normalize_issn(code), "0031-9007")
        self.assertEqual(journals.normalize_issn("2434-561x"), "2434-561X")
        for code in ("", None, "0031-9008", "0031900", "X031-9007", "0000-0000", "0031-9007?x"):
            self.assertEqual(journals.normalize_issn(code), "")

    def test_unsafe_queries_and_bad_checksums_stay_local(self):
        self.assertEqual(journals.lookup("  "), [])
        for value in ("0031-9008", "https://example.org", "user@example.org", "a\nb",
                      "sk-examplekey", "D:\\local", "x" * 161):
            with self.subTest(query=value), self.assertRaises(ValueError):
                journals.lookup(value)
        with self.assertRaises(ValueError):
            journals.verify("../works")
        with self.assertRaises(ValueError):
            journals.read_journal("0031-9007?x", "test")
        self.request.assert_not_called()

    def test_journal_lookup_dedupes_aliases_and_encodes_query(self):
        self.request.return_value = {"items": [PRL, dict(PRL, ISSN=PRL["ISSN"][::-1]),
                                                {"title": "Missing identifiers"}, None]}
        self.assertEqual(journals.lookup(" 能源  A&B "), [EXPECTED])
        target = urlsplit(self.request.call_args.args[0])
        self.assertEqual((target.scheme, target.netloc, target.path), ("https", "api.crossref.org", "/journals"))
        params = parse_qs(target.query)
        self.assertEqual(params["query"], ["能源 A&B"])
        self.assertLessEqual(int(params["rows"][0]), 20)
        self.assertFalse(self.request.call_args.kwargs["allow_redirects"])

    def test_online_and_print_map_to_the_same_identity(self):
        self.request.return_value = PRL
        self.assertEqual(journals.lookup("10797114"), [EXPECTED])
        self.assertTrue(self.request.call_args.args[0].endswith("/journals/1079-7114"))
        self.assertEqual(journals.verify("0031-9007"), EXPECTED)
        with self.assertRaises(ValueError):
            journals.verify("0028-0836")
        self.request.return_value = {"title": "Online only", "ISSN": ["1079-7114"]}
        self.assertEqual(journals.verify("10797114")["issn"], "1079-7114")

    def test_no_results_are_distinct_from_broken_responses(self):
        self.request.return_value = {"items": []}
        self.assertEqual(journals.lookup("unmatched"), [])
        self.assertEqual(journals.read_journal("0031-9007", "New journal"), [])
        self.request.return_value = {"unexpected": "private"}
        with self.assertRaises(ValueError):
            journals.lookup("journal")
        response = requests.Response()
        response.status_code = 404
        self.request.side_effect = requests.HTTPError("private URL", response=response)
        self.assertEqual(journals.lookup("1079-7114"), [])
        with self.assertRaises(ValueError):
            journals.verify("1079-7114")
        response.status_code = 429
        with self.assertRaises(ValueError) as ctx:
            journals.lookup("private")
        self.assertNotIn("private", str(ctx.exception))
        self.assertIn("429", str(ctx.exception))

    def test_only_verified_journal_articles_and_no_duplicate_doi(self):
        article = dict(PRL, title=["An article"], DOI="10.1234/Abc", type="journal-article",
                       abstract="<p>Abstract Result</p>", published={"date-parts": [[2026, 6, 1]]})
        self.request.return_value = {"items": [
            article, dict(article, DOI="10.1234/abc"),
            dict(article, ISSN=["0028-0836"], DOI="10.1234/other"),
            dict(article, type="posted-content", DOI="10.1234/preprint"),
            dict(article, DOI="bad link"), dict(article, title=[]),
            dict(article, DOI="10.1234/update", **{"update-to": [{"type": "correction"}]}),
            None,
        ]}
        paper, = journals.read_journal("10797114", PRL["title"])
        self.assertEqual(paper["source"], PRL["title"])
        self.assertEqual(paper["journal"], PRL["title"])
        self.assertEqual((paper["date"], paper["doi"], paper["excerpt"]), ("2026-06-01", "10.1234/abc", "Result"))
        endpoint = urlsplit(self.request.call_args.args[0])
        self.assertEqual(endpoint.path, "/journals/1079-7114/works")
        params = parse_qs(endpoint.query)
        self.assertEqual(params["rows"], ["30"])
        self.assertIn("ISSN", params["select"][0].split(","))
        self.assertIn("update-to", params["select"][0].split(","))
        self.assertNotIn("reference", params["select"][0].split(","))
