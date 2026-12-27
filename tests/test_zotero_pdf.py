"""Exercise a local linked PDF with a simulated Zotero server, never a real library."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import requests

from labbrief import store as s
from labbrief.zotero import zotero_local as z


def record(key, **data):
    return {"library": {"type": "user"}, "key": key, "data": {"key": key, **data}}


class ZoteroPDFTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.file = home / "测试 文章 #1.pdf"
        self.file.write_bytes(b"%PDF-1.4\nprivate test content\n%%EOF")
        self.original = self.file.stat()
        self.paper = dict(type="paper", doi="10.1234/test", title="Thermal transport in SiC")
        self.parent = record("PAPERAAA", itemType="journalArticle", DOI="10.1234/TEST", title="Different")
        self.children = []
        self.posts = []
        self.outcome = ""
        for ctx in (
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", PERSONAL=True, DEMO=False),
            patch.object(requests.Session, "send", autospec=True, side_effect=self.send),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def send(self, session, req, **kwargs):
        self.assertFalse(session.trust_env)
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(req.url.startswith(z.BASE))
        route = urlsplit(req.url).path.removeprefix("/api/")
        r = requests.Response()
        r.status_code = 200
        r.headers.update({"Zotero-Server-ID": "local", "Zotero-API-Version": "3", "Last-Modified-Version": "8"})
        if route:
            self.assertEqual(req.headers["Zotero-Server-ID"], "local")
        if route != "users/0/items":
            self.assertNotIn("Zotero-API-Key", req.headers)
        if req.method == "POST":
            self.posts.append(route)
        else:
            self.assertEqual(req.method, "GET")
        if route in ("", "users/0/collections"):
            result = []
        elif route == "users/0/items/PAPERAAA":
            result = self.parent
        elif route == "users/0/items/PAPERAAA/children":
            result = self.children
            if self.outcome == "changed":
                r.headers["Last-Modified-Version"] = "9"
        elif route == "local/authorize":
            if self.outcome == "replace":
                self.file.write_bytes(b"%PDF-1.7\nreplacement\n%%EOF")
            if self.outcome == "deny":
                r.status_code = 403
            result = {"key": "A" * 32, "remember": False}
        elif route == "users/0/items":
            self.assertEqual(req.headers["If-Unmodified-Since-Version"], "8")
            self.assertEqual(req.headers["Zotero-API-Key"], "A" * 32)
            self.assertEqual(len(req.headers["Zotero-Write-Token"]), 32)
            item, = json.loads(req.body)
            self.assertLess(list(item).index("linkMode"), list(item).index("path"))
            self.assertEqual(item, dict(itemType="attachment", parentItem="PAPERAAA", title="PDF",
                                        path=str(self.file), contentType="application/pdf", linkMode="linked_file"))
            if self.outcome == "timeout":
                raise requests.Timeout("private trace")
            if self.outcome == "stale":
                r.status_code = 412
            attachment = record("ATTACHAA", **item)
            self.children.append(attachment)
            result = {"successful": {"0": attachment}, "success": {"0": "ATTACHAA"}, "failed": {}}
        elif route == "users/0/items/ATTACHAA":
            result = self.children[-1]
            if self.outcome in ("relative", "wrong-base"):
                result["data"]["path"] = "attachments:" + self.file.name
            if self.outcome == "wrong-parent":
                result["data"]["parentItem"] = "OTHERAAA"
            if self.outcome == "wrong-file":
                result["data"]["path"] += ".different"
        elif route == "users/0/items/ATTACHAA/file/view/url":
            url = self.file.as_uri() if self.outcome == "relative" else "https://example.org/private.pdf"
            r._content = url.encode()
            return r
        else:
            self.fail(route)
        if isinstance(result, list):
            r.headers["Total-Results"] = str(len(result))
        r._content = json.dumps(result).encode()
        return r

    def link(self):
        return z.attach_pdf(self.paper, self.file, "PAPERAAA", expected_stat=self.original)

    def test_explicit_link_no_repeat_and_no_file_copy(self):
        self.assertEqual(self.link(), {"state": "linked", "key": "PAPERAAA", "attachmentKey": "ATTACHAA"})
        with self.assertRaisesRegex(ValueError, "已有 PDF"):
            self.link()
        self.assertEqual(self.posts, ["local/authorize", "users/0/items"])
        self.assertEqual(self.file.read_bytes(), b"%PDF-1.4\nprivate test content\n%%EOF")

    def test_base_directory_and_title_only_match(self):
        self.outcome = "relative"
        self.parent["data"].update(title="Thermal  Transport in SiC", DOI="")
        self.assertEqual(self.link()["state"], "linked")

    def test_mismatch_group_trash_or_unclear_attachment_stops_before_grant(self):
        for changes in ({"DOI": "10.1234/other", "title": self.paper["title"]}, {"DOI": ""},
                        {"itemType": "note"}, {"deleted": 1}, {"key": "OTHERAAA"}):
            with patch.dict(self.parent["data"], changes), self.assertRaises(ValueError):
                self.link()
        with patch.dict(self.parent["library"], type="group"), self.assertRaises(ValueError):
            self.link()
        self.children.append(record("ATTACHBB", itemType="attachment", parentItem="PAPERAAA",
                                    linkMode="linked_file", contentType="application/octet-stream"))
        with self.assertRaisesRegex(ValueError, "不完整"):
            self.link()
        self.assertFalse(self.posts)

    def test_file_replaced_before_or_during_grant(self):
        self.outcome = "replace"
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "已变化"):
                self.link()
        self.assertEqual(self.posts, ["local/authorize"])
        self.file.write_bytes(b"<html>login</html>")
        with self.assertRaisesRegex(ValueError, "PDF"):
            self.link()
        self.assertEqual(self.posts, ["local/authorize"])

    def test_uncertain_write_or_readback_is_never_retried(self):
        for outcome in ("wrong-parent", "wrong-file", "wrong-base", "timeout", "stale", "deny", "changed"):
            with self.subTest(outcome=outcome):
                self.outcome = outcome
                self.posts.clear()
                self.children.clear()
                with self.assertRaises(ValueError) as problem:
                    self.link()
                self.assertNotIn("private", str(problem.exception))
                self.assertNotIn(str(self.file), str(problem.exception))
                self.assertEqual(self.posts.count("users/0/items"), int(outcome not in ("deny", "changed")))

    def test_scope_and_key_guard(self):
        with patch.object(s, "PERSONAL", False), self.assertRaises(ValueError):
            self.link()
        with self.assertRaises(ValueError):
            z.attach_pdf(self.paper, self.file, "../other")
        with patch.dict(self.paper, type="clue"), self.assertRaises(ValueError):
            self.link()
        self.assertFalse(self.posts)
