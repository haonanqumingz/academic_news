"""Exercise public metadata shapes with synthetic, offline replies."""

import json
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import requests

from labbrief.papers import open_access as oa

DOI = "10.1234/test"
PAPER = dict(type="paper", doi=DOI, title="private-title", excerpt="private-note",
             url="https://example.org/private?token=secret", private=True)
PDF = "https://example.org/paper.pdf"
PMC = "https://europepmc.org/articles/PMC123?pdf=render"


class OpenAccessTests(unittest.TestCase):
    def setUp(self):
        self.locations = []
        self.rows = []
        self.alex = {"doi": "https://doi.org/" + DOI.upper(), "locations": self.locations}
        self.pmc = {"resultList": {"result": self.rows}, "hitCount": 0}
        self.calls = []
        block = patch.object(requests.Session, "send", autospec=True, side_effect=self.respond)
        block.start()
        self.addCleanup(block.stop)

    def respond(self, session, req, **options):
        self.assertEqual(req.method, "GET")
        self.assertNotIn("Authorization", req.headers)
        self.assertNotIn("Cookie", req.headers)
        self.assertIsNone(req.body)
        self.assertFalse(options["allow_redirects"])
        self.assertLessEqual(sum(options["timeout"]), 10)
        self.calls.append(req.url)
        url = urlsplit(req.url)
        self.assertEqual(url.scheme, "https")
        if url.netloc == "api.openalex.org":
            self.assertEqual(url.path, "/works/https://doi.org/" + DOI)
            self.assertEqual(parse_qs(url.query), {"select": ["doi,locations"]})
            payload = self.alex
        else:
            self.assertEqual(url.netloc, "www.ebi.ac.uk")
            self.assertEqual(url.path, "/europepmc/webservices/rest/search")
            self.assertEqual(parse_qs(url.query), {
                "query": [f'DOI:"{DOI}"'], "resultType": ["core"], "pageSize": ["3"], "format": ["json"],
            })
            payload = self.pmc
        if isinstance(payload, Exception):
            raise payload
        r = requests.Response()
        r._content_consumed = True
        r._content = json.dumps(payload).encode()
        r.status_code = payload if isinstance(payload, int) else 200
        return r

    def test_only_public_metadata_by_doi_and_prioritize_pdf(self):
        self.locations.extend([
            dict(is_oa=True, landing_page_url="https://doi.org/" + DOI),
            dict(is_oa=True, version="acceptedVersion", pdf_url=PDF),
            dict(is_oa=True, version="publishedVersion", pdf_url=PDF, license="cc-by"),
            dict(is_oa=False, pdf_url="https://example.org/closed.pdf"),
            dict(is_oa=True, raw_type="Dataset", pdf_url="https://example.org/data.pdf"),
            dict(is_oa=True, doi="10.1234/other", pdf_url="https://example.org/other.pdf"),
            dict(is_oa=True, version="submittedVersion", doi="10.48550/arxiv.1706.03762",
                 pdf_url="https://arxiv.org/pdf/1706.03762"),
        ])
        self.rows.append(dict(doi=DOI, license="cc by", fullTextUrlList={"fullTextUrl": [
            dict(availabilityCode="OA", documentStyle="pdf", url=PMC),
            dict(availabilityCode="OA", documentStyle="abs", url="https://example.org/abstract"),
            dict(availabilityCode="S", documentStyle="html", url="https://example.org/paid"),
        ]}))
        result = oa.lookup(PAPER)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(result["state"], "found")
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["links"][0], dict(
            url=PDF, source="OpenAlex", kind="pdf", version="出版版", license="cc-by",
        ))
        self.assertEqual([x["kind"] for x in result["links"]], ["pdf", "pdf", "pdf", "page"])
        self.assertEqual(result["links"][1]["version"], "投稿版或预印本")
        self.assertEqual(result["links"][2]["url"], PMC)

    def test_arxiv_preserves_explicit_versions_without_network(self):
        for item, identifier in [
            (dict(doi="10.48550/arXiv.1706.03762"), "1706.03762"),
            (dict(url="https://arxiv.org/pdf/2401.02023v2.pdf"), "2401.02023v2"),
            (dict(url="http://arxiv.org/abs/cond-mat/0001012v1"), "cond-mat/0001012v1"),
        ]:
            result = oa.lookup(dict(type="paper", **item))
            self.assertEqual(result["state"], "found")
            self.assertEqual(result["links"][0]["url"], "https://arxiv.org/pdf/" + identifier)
        self.assertFalse(self.calls)

    def test_no_matching_on_free_text_or_untrusted_identifiers(self):
        for doc in (
            dict(PAPER, type="clue"), dict(PAPER, wx=True), dict(PAPER, doi=""),
            dict(PAPER, doi=DOI + "/../token"), dict(PAPER, doi=DOI + "?private=1"),
            dict(PAPER, doi="10.48550/arXiv.1706.03762/foo"),
            dict(PAPER, doi="", url="https://arxiv.org.example.org/abs/1706.03762"),
            dict(PAPER, doi="", url="https://arxiv.org/abs/1706.03762?key=secret"),
        ):
            self.assertEqual(oa.lookup(doc)["state"], "unsupported")
        self.assertFalse(self.calls)

    def test_unsafe_candidates_are_never_followed_or_returned(self):
        for url in (
            "https://example.org/paper?token=bad", "https://example.org/redirect/abc",
            "https://example.org/%74oken/foo", "https://example.org/%0a",
            "https://example.org/archive?next=https://other.org", "file:///folder/paper.pdf",
            "https://127.0.0.1/path", "https://localhost/paper", "https://example.local/paper",
            "https://0x7f.0x1/paper", "https://127.0.0.1.nip.io/", "https://[::1]/",
            "https://user:pass@example.org/", "http://example.org/paper.pdf",
            "https://example.org:443@localhost/", "javascript:alert(1)", "https://doi.org/10.1234/wrong",
        ):
            self.locations.append(dict(is_oa=True, pdf_url=url))
        result = oa.lookup(PAPER)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(result["links"], [])
        self.assertEqual(result["state"], "missing")

    def test_mismatch_and_bad_responses_do_not_hide_other_sources(self):
        self.locations.append(dict(is_oa=True, pdf_url=PDF, version="acceptedVersion"))
        self.rows.append(dict(doi="10.1234/other"))
        result = oa.lookup(PAPER)
        self.assertEqual(result["state"], "found")
        self.assertIn("Europe PMC", result["issues"][0])
        self.assertEqual(result["links"][0]["version"], "作者接受稿")
        self.alex["doi"] = "10.1234/wrong"
        result = oa.lookup(PAPER)
        self.assertEqual(result["state"], "unavailable")
        self.assertEqual(result["links"], [])

    def test_negative_and_network_failure_are_distinct(self):
        self.alex = 404
        self.assertEqual(oa.lookup(dict(type="paper", url="https://doi.org/" + DOI))["state"], "missing")
        for self.alex in (429, 302, {"other": "private-note"}, requests.Timeout("private-note")):
            result = oa.lookup(PAPER)
            self.assertEqual(result["state"], "unavailable")
            self.assertNotIn("private-note", str(result))
        self.alex = self.pmc = requests.Timeout()
        self.assertEqual(len(oa.lookup(PAPER)["issues"]), 2)
