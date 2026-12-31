"""Repeatable synthetic personal-library tests. No desktop or network required."""

import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from labbrief.zotero import zotero_learning as learning, zotero_local as z


def record(key, **fields):
    return {"key": key, "library": {"type": "user"}, "data": {"key": key, **fields}}


def paper(n, title, **fields):
    data = dict(itemType="journalArticle", title=title, dateAdded=f"2026-11-{n:02}T09:00:00Z",
                DOI=f"10.1111/paper.{n}", collections=["PARENTAA"], publicationTitle="Test Journal",
                abstractNote="private abstract", extra="private notes")
    return record(f"P{n:07}", **dict(data, **fields))


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.folders = [
            record("PARENTAA", name="Materials", parentCollection=False),
            record("CHILDAAA", name="Interfaces", parentCollection="PARENTAA"),
            record("SIBLINGA", name="Materials / Other", parentCollection=False),
        ]
        self.calls = []
        self.rows = {}
        self.error = None
        mock = patch.object(requests.Session, "send", autospec=True, side_effect=self.respond)
        mock.start()
        self.addCleanup(mock.stop)

    def respond(self, session, req, **options):
        self.assertEqual(req.method, "GET")
        self.assertFalse(session.trust_env)
        self.assertFalse(options["allow_redirects"])
        self.assertNotIn("Zotero-API-Key", req.headers)
        self.assertTrue(req.url.startswith(z.BASE))
        url = urlsplit(req.url)
        path = url.path.removeprefix("/api/")
        self.calls.append(path)
        r = requests.Response()
        r.status_code = 200
        r.headers.update({"Zotero-Server-ID": "local", "Zotero-API-Version": "3",
                          "Last-Modified-Version": "5"})
        params = parse_qs(url.query)
        if not path:
            rows = []
        elif path == "users/0/collections":
            rows = self.folders
        else:
            self.assertRegex(path, r"^users/0/(collections/[A-Z0-9]{8}/)?items/top$")
            self.assertEqual(params["itemType"], ["journalArticle || conferencePaper || preprint"])
            self.assertEqual(params["includeTrashed"], ["0"])
            self.assertEqual(params["sort"], ["dateAdded"])
            self.assertEqual(params["direction"], ["desc"])
            if self.error == "offline":
                raise requests.Timeout("private server details")
            if self.error == "changed":
                r.headers["Last-Modified-Version"] = "6"
            key = path.split("/")[3] if "collections" in path else ""
            rows = self.rows[key]
        start = int(params.get("start", [0])[0])
        r.headers["Total-Results"] = str(len(rows))
        r._content = json.dumps(rows[start:start + 100]).encode()
        return r

    def test_read_only_old_local_api_never_grants_writes(self):
        with requests.Session() as session:
            original = session.request
            def read(*args, **kwargs):
                response = original(*args, **kwargs)
                response.headers.pop("Zotero-Server-ID", None)
                return response
            session.request = read
            library = z.LocalLibrary(session, read_only=True)
            self.assertIn("PARENTAA", library.paths)
            with self.assertRaises(ValueError):
                library.authorize()
            with self.assertRaises(ValueError):
                library.request("users/0/items", body=[])
            with self.assertRaises(ValueError):
                z.LocalLibrary(session)

    def test_collection_tree_uses_keys_not_path_prefixes_and_merges_recent(self):
        options = learning.collections()
        self.assertEqual(len(options), 3)
        self.assertIn({"key": "CHILDAAA", "name": "我的文库 / Materials / Interfaces"}, options)
        self.rows["PARENTAA"] = [paper(2, "Thermal boundary A"), paper(1, "Oldest")]
        self.rows["CHILDAAA"] = [paper(3, "Thermal boundary B", collections=["CHILDAAA"])]
        with patch.object(learning, "LIMIT", 2):
            profile = learning.learn("PARENTAA")
        self.assertTrue(profile["limited"])
        self.assertEqual(profile["scope"], "我的文库 / Materials")
        self.assertEqual(profile["count"], 2)
        self.assertIn({"name": "Thermal boundary", "count": 2}, profile["terms"])
        self.assertNotIn("users/0/items/top", self.calls)
        self.assertNotIn("users/0/collections/SIBLINGA/items/top", self.calls)

    def test_no_duplicate_counts_or_individual_records(self):
        author = dict(creatorType="author", firstName="Alex", lastName="Smith")
        guest = dict(creatorType="author", firstName="One", lastName="Guest")
        editor = dict(creatorType="editor", firstName="Not", lastName="Author")
        first = paper(1, "Effect of SiC on SiC transport", creators=[author, guest, editor, author])
        self.rows[""] = [
            first, first, paper(2, "EFFECT OF SiC on SiC TRANSPORT"),
            paper(3, "Different title", DOI="https://doi.org/10.1111/PAPER.1"),
            paper(4, "Study of SiC under field", creators=[author, editor], itemType="conferencePaper"),
            paper(5, "Study of SiC nanowires", itemType="preprint"),
            paper(6, "Deleted", deleted=True), paper(7, "Attachment", itemType="attachment"),
            paper(8, "Note", itemType="note"), paper(9, "Website", itemType="webpage"),
        ]
        p = learning.learn()
        self.assertEqual(p["count"], 3)
        self.assertFalse(p["limited"])
        self.assertEqual(p["authors"], [{"name": "Alex Smith", "count": 2}])
        self.assertEqual(p["journals"], [])
        self.assertEqual(p["terms"], [{"name": "SiC", "count": 3}])
        for word in ("private", "P0000001", "One Guest", "10.1111", "transport", "nanowires"):
            self.assertNotIn(word, str(p))

    def test_match_word_boundaries_chinese_hyphens_and_full_names(self):
        self.rows[""] = [
            paper(1, "1. 热边界电阻的研究 SiC thermal conductivity"),
            paper(2, "2. 热边界电阻的进展 SiC thermal conductivity"),
        ]
        p = learning.learn()
        p["authors"] = [{"name": "Alex Smith", "count": 2}]
        for title in ("超薄膜热边界电阻", "Room-temperature thermal-conductivity", "4H-SiC"):
            bonus, reasons = learning.match(dict(type="paper", title=title), p)
            self.assertEqual(bonus, 2)
            self.assertTrue(reasons[0].startswith("主题 · "))
        obj = dict(type="paper", title="Physics with SICily", authors="Smith; Alex Smithson",
                   journal="Test Journal Reports")
        self.assertEqual(learning.match(obj, p), (0, []))
        obj.update(authors="Smith, Alex; Other Guest", journal="TEST JOURNAL")
        self.assertEqual(learning.match(obj, p), (2, ["作者 · Alex Smith", "期刊 · Test Journal"]))
        obj.update(title="SiC")
        self.assertEqual(learning.match(obj, p)[0], 3)
        self.assertEqual(learning.match(dict(obj, type="clue"), p), (0, []))
        self.assertEqual(learning.match(dict(obj, topic="ai"), p), (0, []))
        self.assertEqual(learning.match(obj, None), (0, []))

    def test_material_aliases_and_self_interstitial_do_not_promote_unrelated_titles(self):
        self.rows[""] = [paper(1, "Self-interstitial defects in silicon carbide"),
                         paper(2, "Self interstitial defect in 碳化硅")]
        p = learning.learn()
        self.assertIn({"name": "SiC", "count": 2}, p["terms"])
        self.assertNotIn("self", [x["name"].lower() for x in p["terms"]])
        for title in ("SiC", "Silicon-carbide devices", "碳化硅材料", "Interstitial defects"):
            self.assertEqual(learning.match(dict(type="paper", title=title), p)[0], 2)
        for title in ("Self-assembly", "Classic spin systems", "Sicily"):
            self.assertEqual(learning.match(dict(type="paper", title=title), p), (0, []))

    def test_adjacent_chinese_aliases_and_mixed_language_titles(self):
        profile = {"terms": [{"name": "thermal conductivity", "count": 2}]}
        for title in ("碳化硅热导率", "SiC导热系数", "分子动力学热导率", "SiO₂热导率"):
            self.assertIn("thermal conductivity", set(learning._terms(title)))
            self.assertEqual(learning.match(dict(type="paper", title=title), profile)[0], 2)
        self.assertNotIn("SiC", set(learning._terms("Sicily自热效应")))

    def test_isolated_collection_cannot_fall_back_to_personal_library(self):
        with self.assertRaises(ValueError):
            learning.learn("../items")
        self.assertFalse(self.calls)
        with self.assertRaisesRegex(ValueError, "不存在"):
            learning.learn("UNKNOWNX")
        self.rows["CHILDAAA"] = [paper(1, "Not in this collection")]
        with self.assertRaisesRegex(ValueError, "已变化"):
            learning.learn("CHILDAAA")
        self.assertNotIn("users/0/items/top", self.calls)

    def test_new_direction_outside_old_top_terms_and_imported_tags(self):
        self.rows[""] = [
            paper(10, "Urban planning and social housing",
                  tags=[{"tag": "Transit access", "type": 1}, {"tag": "Private label"}]),
            paper(9, "Urban planning and open spaces",
                  tags=[{"tag": "Transit access", "type": 1}, {"tag": "Private label"}]),
            paper(1, "Marine geology and coastal change")]
        p = learning.learn(since="2026-11-04T00:00:00Z")
        self.assertEqual(p["newCount"], 2)
        self.assertIn({"name": "Urban planning", "count": 2}, p["recent"])
        self.assertIn({"name": "Transit access", "count": 2}, p["recent"])
        self.assertNotIn("Private label", str(p))
        self.assertEqual(learning.learn(since=p["newest"])["recent"], [])

    def test_pagination_and_limited_flag(self):
        self.rows[""] = [paper(i, f"Heat transfer in sample {i}") for i in range(101, 0, -1)]
        with patch.object(learning, "LIMIT", 101):
            p = learning.learn()
        self.assertEqual(self.calls.count("users/0/items/top"), 2)
        self.assertEqual(p["count"], 101)
        self.assertFalse(p["limited"])
        self.assertEqual(p["journals"][0]["count"], 101)

    def test_empty_or_insufficient_or_inconsistent_library(self):
        self.rows[""] = []
        with self.assertRaisesRegex(ValueError, "没有可用"):
            learning.learn()
        self.rows[""] = [paper(1, "One paper")]
        with self.assertRaisesRegex(ValueError, "至少两篇"):
            learning.learn()
        for mode in ("offline", "changed"):
            self.error = mode
            with self.assertRaises(ValueError) as problem:
                learning.learn()
            self.assertNotIn("private", str(problem.exception))
