"""Offline checks of the public identifiers, edge direction and request budget."""

import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from labbrief.feeds import related, sources


def page(*rows, timeout=False):
    return json.dumps({"results": rows, "meta": {"timed_out": timeout}}).encode()


def work(number, **fields):
    return {
        "id": f"https://openalex.org/W{number}", "doi": f"https://doi.org/10.1234/w{number}",
        "type": "article", "title": f"Item {number}", "is_retracted": False, **fields,
    }


class RelatedTest(unittest.TestCase):
    def setUp(self):
        fetch = patch.object(sources, "fetch")
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)

    def params(self, index):
        request = self.fetch.call_args_list[index]
        target = urlsplit(request.args[0])
        self.assertEqual((target.scheme, target.netloc, target.path), ("https", "api.openalex.org", "/works"))
        self.assertFalse(request.kwargs["allow_redirects"])
        self.assertEqual(request.kwargs["timeout"], (3, 7))
        params = parse_qs(target.query)
        self.assertNotIn("issn", params["filter"][0])
        return params

    def test_no_network_for_missing_invalid_or_disabled_seeds(self):
        for bad in (None, [], "10.1234/xyz", {"10.1234/xyz": 4},
                    ["note 10.1234/xyz", "10.1234/x|W1", "10.1234/x?key=test", work(1)]):
            self.assertEqual(related.read_related(bad), [])
        self.assertEqual(related.read_related(["10.1234/w1"], citations=False, similar=False), [])
        self.fetch.assert_not_called()

    def test_relations_require_exact_id_and_keep_distinct_evidence(self):
        seed1 = work(1, related_works=["https://openalex.org/W3", "W4", "W4", "W6,other:true"])
        seed2 = work(2, related_works=["W4"])
        self.fetch.side_effect = [
            page(seed1, seed2),
            page(work(4, referenced_works=[seed1["id"]]), work(5, referenced_works=[seed2["id"]]),
                 work(1, referenced_works=["W1"]), work(6, referenced_works=["W1"], is_retracted=True)),
            page(work(4, referenced_works=["W2"])),
            page(work(4), work(3, type="review")),
        ]
        rows = related.read_related(["10.1234/W1", "10.1234/w1", "10.1234/w2", {"note": "private"}])
        self.assertEqual(self.params(0)["filter"], ["doi:10.1234/w1|10.1234/w2"])
        self.assertIn("cites:W1,", self.params(1)["filter"][0])
        self.assertIn("cites:W2,", self.params(2)["filter"][0])
        self.assertIn("openalex:W3|W4,", self.params(3)["filter"][0])
        self.assertEqual([v["doi"] for v in rows], ["10.1234/w4", "10.1234/w3"])
        self.assertEqual(rows[0]["related"], [
            {"kind": kind, "doi": f"10.1234/w{n}"} for kind in ("citation", "similar") for n in (1, 2)
        ])
        self.assertEqual(rows[1]["related"], [{"kind": "similar", "doi": "10.1234/w1"}])

    def test_one_branch_can_be_disabled_and_empty_results_are_valid(self):
        self.fetch.side_effect = [page(work(1, related_works=["W4"])), page()]
        self.assertEqual(related.read_related(["10.1234/w1"], similar=False), [])
        self.assertEqual(self.fetch.call_count, 2)
        self.assertNotIn("related_works", self.params(0)["select"][0])
        self.assertIn("cites:", self.params(1)["filter"][0])

    def test_similar_preserves_seed_order_and_rejects_unrelated_records(self):
        self.fetch.side_effect = [
            page(work(1, related_works=["W9", "W8", "W7", "W6"])),
            page(work(6), work(9), work(10), work(7, type="dataset")),
        ]
        rows = related.read_related(["10.1234/w1"], citations=False)
        self.assertEqual(self.fetch.call_count, 2)
        self.assertEqual([v["doi"] for v in rows], ["10.1234/w9", "10.1234/w6"])

    def test_request_budget_and_unmatched_seed(self):
        seeds = [f"10.1234/w{n}" for n in range(1, 9)]
        self.fetch.side_effect = [
            page(*(work(n, related_works=["W9"]) for n in range(1, 4))),
            page(), page(), page(), page(work(9)),
        ]
        result = related.read_related(seeds)
        self.assertEqual(self.params(0)["filter"], ["doi:" + "|".join(seeds[:3])])
        self.assertEqual(self.fetch.call_count, 5)
        self.assertEqual(len(result[0]["related"]), 3)
        self.fetch.side_effect = [page(work(8, related_works=["W7"]))]
        self.assertEqual(related.read_related(seeds), [])
        self.assertEqual(self.fetch.call_count, 6)

    def test_throttling_halts_requests_and_keeps_previous_results(self):
        response = requests.Response()
        response.status_code = 429
        self.fetch.side_effect = [
            page(work(1, related_works=["W3"]), work(2), work(3)),
            page(work(5, referenced_works=["W1"])),
            requests.HTTPError("private URL", response=response),
        ]
        rows = related.read_related(["10.1234/w1", "10.1234/w2", "10.1234/w3"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.fetch.call_count, 3)
        self.assertIn("429", rows.warning)
        self.assertNotIn("private", rows.warning)

    def test_failure_does_not_expose_urls_or_discard_other_branch(self):
        self.fetch.side_effect = [
            page(work(1, related_works=["W2"])), requests.Timeout("private URL"),
            page(work(2), timeout=True),
        ]
        rows = related.read_related(["10.1234/w1"])
        self.assertIn("超时", rows.warning)
        self.assertNotIn("private", rows.warning)
        self.assertEqual(len(rows), 1)
        self.fetch.side_effect = [b"bad JSON", b'{"error":"private URL"}']
        for _ in range(2):
            rows = related.read_related(["10.1234/w1"])
            self.assertEqual(rows, [])
            self.assertNotIn("private", rows.warning)
