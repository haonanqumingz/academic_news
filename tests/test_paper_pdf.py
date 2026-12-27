"""No network, login or Zotero writes. All bytes and responses are synthetic."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from labbrief.papers import paper_pdf as pdf

URL = "https://arxiv.org/pdf/2401.12345v2"
DATA = b"%PDF-1.7\nsynthetic test bytes\n%%EOF\r\n"


class PaperPDFTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name).resolve()
        self.target = self.directory / "中文 论文.pdf"
        self.response = requests.Response()
        self.response.status_code = 200
        self.response.headers["Content-Type"] = "application/pdf; charset=binary"
        self.response._content_consumed = True
        self.response._content = DATA
        block = patch.object(requests.Session, "send", autospec=True, return_value=self.response)
        self.send = block.start()
        self.addCleanup(block.stop)

    def save(self):
        return pdf.download(URL, self.directory, self.target.name)

    def test_one_anonymous_request_one_verified_file(self):
        self.response.headers["Content-Length"] = str(len(DATA))
        self.assertEqual(self.save(), self.target)
        self.assertEqual(self.target.read_bytes(), DATA)
        self.assertEqual(pdf.validate(self.target), len(DATA))
        self.assertEqual(list(self.directory.iterdir()), [self.target])
        self.send.assert_called_once()
        request = self.send.call_args.args[1]
        self.assertEqual((request.method, request.url), ("GET", URL))
        for name in ("Authorization", "Cookie", "Referer"):
            self.assertNotIn(name, request.headers)
        self.assertFalse(self.send.call_args.kwargs["allow_redirects"])
        self.assertTrue(self.send.call_args.kwargs["stream"])

    def test_public_endpoint_allowlist(self):
        for link in (URL, "https://arxiv.org/pdf/cond-mat/0012345.pdf",
                     "https://www.nature.com/articles/s41524-026-02134-6_reference.pdf",
                     "https://europepmc.org/articles/PMC1234?pdf=render",
                     "https://pmc.ncbi.nlm.nih.gov/articles/PMC1234/pdf/nihms1234.pdf"):
            self.assertTrue(pdf.supported(link), link)
        for url in (URL.replace("https:", "http:"), URL + "?token=x", URL + "#fragment",
                    "https://arxiv.org@localhost/pdf/2401.12345", "https://arxiv.org/pdf/../file",
                    "https://arxiv.org.example.org/pdf/2401.12345", "https://arxiv.org/pdf/2400.12345",
                    "https://www.nature.com/articles/%2e%2e/x.pdf", "file:///local.pdf", None):
            self.assertFalse(pdf.supported(url))
            with self.assertRaises(ValueError):
                pdf.download(url, self.directory, self.target.name)
        self.send.assert_not_called()

    def test_http_failures_or_invalid_bytes_leave_no_file(self):
        for status, mime, body in (
            (302, "application/pdf", DATA), (403, "text/html", b"Private Login"),
            (429, "text/plain", b"limit"), (503, "text/html", b"Private server error"),
            (200, "text/html", DATA), (200, "application/pdf", b"<html>Login</html>"),
            (200, "application/pdf", b"%PDF-1.4\npartial"), (200, "application/pdf", DATA + b"trailing html"),
        ):
            self.response.status_code = status
            self.response.headers["Content-Type"] = mime
            self.response._content = body
            with self.assertRaisesRegex(ValueError, "浏览器") as problem:
                self.save()
            self.assertNotIn("Private", str(problem.exception))
            self.assertFalse(list(self.directory.iterdir()))
        self.send.side_effect = requests.Timeout("confidential error")
        with self.assertRaisesRegex(ValueError, "超时") as problem:
            self.save()
        self.assertNotIn("confidential", str(problem.exception))
        self.assertFalse(list(self.directory.iterdir()))

    def test_size_framing_and_deadline_limits(self):
        with patch.object(pdf, "MAX_BYTES", len(DATA) - 1):
            with self.assertRaisesRegex(ValueError, "64 MiB"):
                self.save()
        for length in (str(pdf.MAX_BYTES + 1), "invalid", "1024"):
            self.response.headers["Content-Length"] = length
            with self.assertRaises(ValueError):
                self.save()
        with patch.object(pdf, "monotonic", side_effect=[0, 61]):
            with self.assertRaisesRegex(ValueError, "超时"):
                self.save()
        self.assertFalse(list(self.directory.iterdir()))

    def test_never_replace_including_late_name_collision(self):
        def race(*args, **kwargs):
            self.target.write_bytes(b"original")
            return self.response

        self.send.side_effect = race
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "未覆盖"):
                self.save()
            self.assertEqual(self.target.read_bytes(), b"original")
            self.assertEqual(list(self.directory.iterdir()), [self.target])
        self.send.assert_called_once()

    def test_bad_files_and_locations(self):
        for name in ("../bad.pdf", r"..\bad.pdf", "NUL.pdf", "test.pdf:stream.pdf", "bad.exe", "a\u202e.pdf"):
            with self.assertRaises(ValueError):
                pdf.download(URL, self.directory, name)
        for directory in (Path("relative"), self.directory / "..", Path(r"\\server\share"),
                          Path(r"\\?\C:\folder"), Path("//server/share"), self.directory / "missing"):
            with self.assertRaises(ValueError):
                pdf.download(URL, directory, self.target.name)
            with self.assertRaises(ValueError):
                pdf.validate(directory / self.target.name)
        for body in (b"", b"%PDF-1.5", b"<html>Private</html>%%EOF"):
            self.target.write_bytes(body)
            with self.assertRaises(ValueError):
                pdf.validate(self.target)
        self.target.write_bytes(DATA)
        with patch.object(pdf, "MAX_BYTES", 1), self.assertRaises(ValueError):
            pdf.validate(self.target)
        self.send.assert_not_called()

    def test_file_links_are_not_accepted(self):
        self.target.write_bytes(DATA)
        link = self.directory / "alias.pdf"
        os.link(self.target, link)
        with self.assertRaises(ValueError):
            pdf.validate(link)
        self.send.assert_not_called()
