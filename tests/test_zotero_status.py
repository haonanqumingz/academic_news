"""Read-only status lookups against a simulated local Zotero API."""

import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from labbrief.zotero import zotero_local as z


def record(key, **fields):
    return {"key": key, "library": {"type": "user"}, "data": {"key": key, **fields}}


class ZoteroStatusTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.items = [record("PAPERAAA", itemType="journalArticle", title="Exact title",
                             DOI="10.1234/a", collections=["FOLDERAA"])]
        self.children = {}
        self.paper = dict(id=7, type="paper", title="Original", doi="10.1234/a")
        self.other = dict(id=8, type="clue", title="Other")
        self.failure = {}
        block = patch.object(requests.Session, "send", autospec=True, side_effect=self.respond)
        block.start()
        self.addCleanup(block.stop)

    def respond(self, session, req, **options):
        self.assertEqual(req.method, "GET")
        self.assertFalse(session.trust_env)
        self.assertFalse(options["allow_redirects"])
        self.assertLessEqual(sum(options["timeout"]), 3)
        self.assertNotIn("Zotero-API-Key", req.headers)
        self.assertTrue(req.url.startswith(z.BASE))
        url = urlsplit(req.url)
        path = url.path.removeprefix("/api/")
        params = parse_qs(url.query)
        self.calls.append((session, path))
        r = requests.Response()
        r.status_code = 200
        r.headers.update({"Zotero-Server-ID": "local", "Zotero-API-Version": "3",
                          "Last-Modified-Version": "5"})
        if path:
            self.assertEqual(req.headers["Zotero-Server-ID"], "local")
        if not path:
            rows = []
        elif path == "users/0/collections":
            rows = [record("FOLDERAA", name="Materials", parentCollection=False)]
        elif path == "users/0/items/top":
            self.assertIn(params["qmode"][0], ("fields", "titleCreatorYear"))
            rows = self.items
        elif path.endswith("/children"):
            self.assertRegex(path, r"^users/0/items/[A-Z0-9]{8}/children$")
            self.assertEqual(params["itemType"], ["attachment"])
            self.assertEqual(params["includeTrashed"], ["0"])
            rows = self.children.get(path.split("/")[3], [])
        else:
            self.fail("Unexpected operation")
        r.headers["Total-Results"] = str(len(rows))
        problem = self.failure.get(path)
        if problem == "offline":
            raise requests.Timeout("private server details")
        if problem == "changed":
            r.headers["Last-Modified-Version"] = "6"
        if isinstance(problem, int):
            r.status_code = problem
        r._content = b"malformed private details" if problem == "malformed" else json.dumps(rows).encode()
        return r

    def test_mixed_batch_reuses_connection_and_never_returns_titles_or_paths(self):
        self.items += [
            record("PAPERBBB", title="Other", url="https://example.org/story"),
            record("PAPERCCC", title="Third   STUDY"),
        ]
        self.children["PAPERAAA"] = [
            record("ATTACHAA", itemType="attachment", parentItem="PAPERAAA", linkMode="linked_file",
                   contentType="application/pdf", path=r"C:\private\name.pdf", filename="private.pdf")
        ]
        self.children["PAPERBBB"] = [
            record("ATTACHBB", itemType="attachment", parentItem="PAPERBBB", linkMode="linked_url",
                   contentType="application/pdf"),
            record("ATTACHCC", itemType="attachment", parentItem="PAPERBBB", linkMode="imported_file",
                   contentType="application/pdf", deleted=1),
            record("ATTACHDD", itemType="attachment", parentItem="PAPERBBB", linkMode="imported_url",
                   contentType="text/html", title="private.pdf"),
        ]
        results = z.status_many([
            self.paper, dict(self.other, url="https://example.org/story"),
            dict(id=9, type="paper", title="Third study"), dict(id=10, type="paper", title="Third"),
        ])
        self.assertEqual(results["7"], {
            "state": "existing", "key": "PAPERAAA", "collection": "我的文库 / Materials",
            "matchedBy": "DOI", "pdf": True, "reason": "",
        })
        self.assertEqual(results["8"]["matchedBy"], "链接")
        self.assertIs(results["8"]["pdf"], False)
        self.assertEqual(results["9"]["matchedBy"], "标题")
        self.assertIs(results["9"]["pdf"], False)
        self.assertEqual(results["10"]["state"], "missing")
        self.assertIsNone(results["10"]["pdf"])
        self.assertNotIn("private", str(results))
        self.assertNotIn("Exact title", str(results))
        self.assertEqual(len({session for session, _ in self.calls}), 1)
        self.assertEqual([p for _, p in self.calls].count(""), 1)
        self.assertEqual([p for _, p in self.calls].count("users/0/collections"), 1)

    def test_title_doi_conflict_is_not_a_miss_and_does_not_block_other_records(self):
        results = z.status_many([dict(self.paper, title="Exact title", doi="10.1234/b"), self.other])
        self.assertEqual(results["7"]["state"], "unknown")
        self.assertIn("DOI", results["7"]["reason"])
        self.assertEqual(results["8"]["state"], "missing")

    def test_trashed_parent_and_standalone_attachments_are_not_papers(self):
        self.items[0]["data"]["deleted"] = True
        self.items.append(record("ATTACHAA", title="Original", itemType="attachment", DOI="10.1234/a"))
        self.assertEqual(z.status_many([self.paper])["7"]["state"], "missing")

    def test_failures_are_private_and_never_look_like_missing_items(self):
        for path, failure in (("", "offline"), ("users/0/collections", 403),
                              ("users/0/items/top", "malformed"), ("users/0/items/top", 429)):
            with self.subTest(failure=failure):
                self.failure = {path: failure}
                self.calls.clear()
                results = z.status_many([self.paper, self.other])
                self.assertLessEqual(len(self.calls), 3)
                self.assertNotIn("private", str(results))
                for row in results.values():
                    self.assertEqual(row["state"], "unknown")
                    self.assertTrue(row["reason"])
                    self.assertIsNone(row["pdf"])

    def test_child_query_failure_retains_confirmed_record_only(self):
        self.failure["users/0/items/PAPERAAA/children"] = "offline"
        results = z.status_many([self.paper, self.other])
        self.assertEqual(results["7"]["state"], "existing")
        self.assertEqual(results["7"]["key"], "PAPERAAA")
        self.assertIsNone(results["7"]["pdf"])
        self.assertTrue(results["7"]["reason"])
        self.assertEqual(results["8"]["state"], "unknown")

    def test_pdf_filename_fallback_requires_a_known_file_attachment(self):
        child = record("ATTACHAA", itemType="attachment", parentItem="PAPERAAA",
                       contentType="application/octet-stream", filename="paper.PDF")
        self.children["PAPERAAA"] = [child]
        results = z.status_many([self.paper, self.other])
        self.assertEqual(results["7"]["state"], "existing")
        self.assertIsNone(results["7"]["pdf"])
        self.assertTrue(results["7"]["reason"])
        self.assertEqual(results["8"]["state"], "missing")
        child["data"]["linkMode"] = "imported_url"
        self.assertTrue(z.status_many([self.paper])["7"]["pdf"])

    def test_version_change_invalidates_entire_batch(self):
        self.failure["users/0/items/PAPERAAA/children"] = "changed"
        results = z.status_many([self.other, self.paper])
        self.assertEqual(len(results), 2)
        for row in results.values():
            self.assertEqual(row["state"], "unknown")
            self.assertFalse(row["key"])

    def test_batch_size_and_time_limits(self):
        self.assertEqual(z.status_many([]), {})
        with self.assertRaises(ValueError):
            z.status_many([dict(self.paper, id=i) for i in range(11)])
        self.assertFalse(self.calls)
        with patch.object(z, "monotonic", side_effect=[0, 0, 60]):
            result = z.status_many([self.paper])
        self.assertEqual(result["7"]["state"], "unknown")
        self.assertEqual(len(self.calls), 1)
