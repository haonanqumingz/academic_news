"""Synthetic daily editions. No app settings, external requests or persistent database."""

import sqlite3
import unittest
from unittest.mock import patch

import mobile_push
from labbrief import store as s
from labbrief.notifications import mobile_evidence


KEY = "SCTOfflineOnly"


class MobileEvidenceTests(unittest.TestCase):
    def setUp(self):
        for target in ("socket.getaddrinfo", "socket.socket.connect"):
            block = patch(target, side_effect=AssertionError("offline"))
            block.start()
            self.addCleanup(block.stop)
        self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.executescript("""
            CREATE TABLE docs(id INTEGER PRIMARY KEY, canonical TEXT UNIQUE);
            CREATE TABLE evidence(doc INTEGER, owner INTEGER, source TEXT, payload TEXT, created TEXT,
                                  PRIMARY KEY(doc,owner,source));
            CREATE TABLE activities(uid INTEGER, doc INTEGER, kind TEXT);
        """)

    def paper(self, code="npj", owner=0, **fields):
        obj = dict({"type": "paper", "title": "Phonons", "doi": "10.1234/test"}, **fields)
        doc = s.put(self.c, obj, owner, code)
        return dict(s.clean(obj), id=doc, private=bool(owner))

    def extract(self, *items):
        self.c.execute("PRAGMA query_only=ON")
        try:
            return mobile_evidence.public_papers(self.c, items, KEY, mobile_push._link)
        finally:
            self.c.execute("PRAGMA query_only=OFF")

    def test_only_matching_public_fields_and_public_topic_vocabulary(self):
        item = self.paper(excerpt="RSS text", evidence="订阅描述", journal="RSS")
        self.paper(
            "openalex", journal="J. Materials", authors="A. Li; B. Wu", date="2025-04-30",
            excerpt="We study thermal transport.\nBy molecular dynamics.", evidence="论文摘要",
            summary="Personal review", tags=["Hidden tag", "气候"], url="http://localhost/private",
        )
        self.paper("prl", title="Other title", evidence="论文摘要", excerpt="wrong " * 100)
        snapshot = dict(
            item, source="Private source", journal="Draft", date="1970", authors="Reader",
            summary="Model text", generated=True, headline="AI", excerpt="Comment", tags=["能源"],
            actions=["收藏"], reason="Reader preference", rating=5,
        )
        self.assertEqual(self.extract(snapshot), [dict(
            id=item["id"], title="Phonons", link="https://doi.org/10.1234/test", year="2025",
            authors="A. Li; B. Wu", journal="J. Materials",
            abstract="We study thermal transport. By molecular dynamics.",
            tags=["分子动力学", "传热", "声子"],
        )])

    def test_metadata_only_for_unverified_excerpts_and_no_fallback_to_summary(self):
        self.paper("crossref")  # Sparse duplicate must not hide richer public metadata.
        for label in ("订阅描述", "仅题录", "联网检索", "导入摘录", "论文摘要解读", "科学漫游"):
            with self.subTest(label=label):
                item = self.paper(evidence=label, excerpt="DFT", summary="Something", date="2026")
                paper, = self.extract(item)
                self.assertEqual(paper["abstract"], "")
                self.assertEqual(paper["year"], "2026")
                self.assertEqual(paper["tags"], ["声子"])

    def test_strict_snapshot_and_evidence_gates(self):
        item = self.paper()
        for changes in (
            {"private": True}, {"private": None}, {"private": 0}, {"has_private": True},
            {"blocked": "ad"}, {"archivedFeed": True}, {"wx": True}, {"type": "clue"},
            {"topic": "ai"}, {"activity": {"read": "yesterday"}}, {"activity": {"dismiss": True}},
            {"id": True}, {"id": 2**80}, {"id": "1"}, {"doi": []}, {"url": {}},
            {"title": "Phonons "}, {"doi": "10.1234/different"},
        ):
            with self.subTest(changes=changes):
                self.assertEqual(self.extract(dict(item, **changes)), [])
        for changes in ({"type": "ai"}, {"topic": "ai"}, {"generated": True}, {"blocked": True},
                        {"archivedFeed": True}, {"source": "联网检索 · BOCHA"}, {"doi": "10.1234/x"}):
            with self.subTest(changes=changes):
                self.c.execute("UPDATE evidence SET payload=?", (s.pack(dict(item, **changes)),))
                self.assertEqual(self.extract(item), [])
        self.c.execute("UPDATE evidence SET payload='broken'")
        self.assertEqual(self.extract(None, item), [])

    def test_nonfeed_sources_and_mixed_ownership_even_after_snapshot(self):
        entries = [
            self.paper(code, doi=f"10.1234/{i}", excerpt="DFT", evidence="论文摘要")
            for i, code in enumerate(("websearch", "manual:1", "shared", "ris", "wxmat", "hf"))
        ]
        entries.append(dict(self.paper("openalex", owner=1, doi="10.1234/private"), private=False))
        public = self.paper()
        self.assertEqual(self.extract(*entries, public), self.extract(public))
        self.assertEqual(len(self.extract(public)), 1)
        self.paper("ris", owner=1, title="Private notes")
        self.assertEqual(self.extract(public), [])

    def test_current_read_and_dismiss_actions_only_for_the_personal_reader(self):
        item = self.paper()
        for kind in ("read", "dismiss"):
            self.c.execute("INSERT INTO activities VALUES(1,?,?)", (item["id"], kind))
            self.assertEqual(self.extract(item), [])
            self.c.execute("UPDATE activities SET uid=2")
            self.assertEqual(len(self.extract(item)), 1)
        self.c.execute("INSERT INTO activities VALUES(1,?,'want')", (item["id"],))
        self.assertEqual(len(self.extract(item)), 1)

    def test_first_verified_doi_or_allowed_url_wins_in_edition_order(self):
        url = "https://www.nature.com/articles/s1234-56"
        doi_item = self.paper(url=url)
        url_item = self.paper(doi="", url=url)
        preprint = self.paper("arxiv", title="MLIP", doi="", url="https://arxiv.org/abs/2601.12345")
        invalid = self.paper(doi="", url=url + "?token=private")
        result = self.extract(invalid, preprint, doi_item, preprint, url_item, doi_item)
        self.assertEqual([p["id"] for p in result], [preprint["id"], doi_item["id"]])
        self.assertEqual([p["link"] for p in self.extract(url_item, doi_item)], [url])

    def test_drop_unsafe_optional_fields_and_reject_unsafe_required_fields(self):
        for risk in (
            "reader@example.org", "ftp://domain.test", "file:///private", r"C:\Users\reader",
            r"\\Lab\private", "/home/me/path", "127.0.0.1", KEY.lower(), "SCTOtherSecret123",
            "sk-fake-private", "sendkey=private", "[Click](relative)", "<img src=x>",
            "&lt;script&gt;", "javascript:bad()", "foo\u202ecom", "reader%40example.test",
            "private.example/note", "https:private", "路径/home/me", "密钥=private",
            "reader%2540secret", "SCT%4FfflineOnly",
        ):
            with self.subTest(risk=risk):
                item = self.paper(
                    journal=risk, authors=risk, date="2025-" + risk, evidence="论文摘要",
                    excerpt="thermal transport " + risk,
                )
                paper, = self.extract(item)
                for key in ("journal", "authors", "year", "abstract"):
                    self.assertEqual(paper[key], "")
                self.assertEqual(paper["tags"], ["声子"])
                self.assertEqual(self.extract(self.paper(title="Title " + risk)), [])
        self.assertEqual(self.extract(self.paper(doi="10.1234/" + KEY)), [])
        self.assertEqual(self.extract(self.paper(doi="10.1234/https://evil.test")), [])
        title = "Thermal transport in Si [100] for x < 2"
        item = self.paper(title=title, doi="10.1234/j.materials.123")
        self.assertEqual(self.extract(item)[0]["title"], title)
