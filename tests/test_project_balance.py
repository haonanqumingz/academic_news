"""Offline migration and ranking checks for weighted personal projects."""

import datetime as dt
import sqlite3
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from labbrief import store as s
from labbrief.recommendations import editor, research_projects


class ProjectBalanceTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        home = Path(enter(tempfile.TemporaryDirectory()))
        enter(patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", PERSONAL=True, DEMO=False))
        enter(patch("labbrief.llm.load_config", return_value=None))
        enter(patch("requests.sessions.Session.send", side_effect=AssertionError("offline")))
        today = dt.datetime(2026, 4, 20, 8, tzinfo=s.CN)
        enter(patch.object(s, "now", return_value=today))
        enter(patch.object(editor, "now", return_value=today))
        # Start with the previous schema so the same tests exercise migrated data.
        with s.db() as c:
            c.execute("""CREATE TABLE research_projects(
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, terms TEXT NOT NULL)""")
            c.executemany("INSERT INTO research_projects(id,name,terms) VALUES(?,?,?)",
                          [(i, f"Project {i}", s.pack([f"Topic{i}"])) for i in (1, 2, 3)])
        s.init()
        self.c = enter(s.db())
        self.pref = s.rules(self.c, 1)
        self.pref["smart_curate"] = False
        self.topic = self.pref["topics"]["paper"]
        self.topic.update(any=["SiC", "TCAD", "MOSFET"])

    def weight_projects(self):
        self.c.executemany("UPDATE research_projects SET weight=? WHERE id=?", [(4, 1), (3, 2), (2, 3)])

    def paper(self, project, title, age=0, **fields):
        date = (s.now().date() - dt.timedelta(days=age)).isoformat()
        obj = dict(type="paper", title=title, tags=[f"Topic{project}"], date=date, **fields)
        return s.put(self.c, obj, 0, "manual")

    def check_order(self, expected):
        self.topic["limit"] = len(expected)
        selected, _ = editor.selection(self.c, 1, self.pref)
        pool, _ = editor.candidate_pool(self.c, 1, self.pref, max_paper=len(expected))
        self.assertEqual([p["id"] for p in selected], expected)
        self.assertEqual([p["id"] for p in pool], expected)
        self.assertEqual([(p["score"], p["reason"]) for p in selected],
                         [(p["score"], p["reason"]) for p in pool])
        return selected

    def test_shared_zotero_topic_does_not_move_a_lone_method_above_project_evidence(self):
        self.c.execute("UPDATE research_projects SET terms=? WHERE id=1", (s.pack(["battery", "diffusion"]),))
        self.c.execute("UPDATE research_projects SET terms=? WHERE id=2", (s.pack(["catalyst", "reaction"]),))
        lone = self.paper(1, "Machine learning for battery production")
        strong = self.paper(1, "Machine learning for battery diffusion")
        explicit = self.paper(1, "Machine learning for battery screening")
        self.c.execute("INSERT INTO paper_projects(doc,project) VALUES(?,1)", (explicit,))
        profile = dict(terms=[{"name": "machine learning", "count": 5}])
        docs = s.visible(self.c, 1)
        groups = editor.Ranking(self.c, 1, docs).groups
        scores = editor.learning_signals(self.c, 1, docs, profile, groups=groups)
        self.assertEqual([scores[x][0] for x in (lone, strong, explicit)], [0.5, 2, 2])
        self.assertNotIn(lone, groups.related)

    def test_old_projects_keep_their_terms_and_default_order_after_migration(self):
        rows = self.c.execute("SELECT id,name,terms,weight FROM research_projects ORDER BY id")
        self.assertEqual([tuple(row) for row in rows],
                         [(i, f"Project {i}", s.pack([f"Topic{i}"]), 1) for i in (1, 2, 3)])
        first = self.paper(1, "SiC contacts")
        second = self.paper(2, "SiC diodes")
        third = self.paper(2, "SiC detectors")
        rows = self.check_order([third, second, first])
        self.assertFalse(any("项目均衡" in row["reason"] for row in rows))
        self.weight_projects()
        self.c.commit()
        s.init()
        weights = dict(self.c.execute("SELECT id,weight FROM research_projects"))
        self.assertEqual(weights, {1: 4, 2: 3, 3: 2})
        for invalid in (0, 11):
            with self.assertRaises(sqlite3.IntegrityError):
                self.c.execute("UPDATE research_projects SET weight=? WHERE id=1", (invalid,))

    def test_close_scores_share_nine_places_four_three_two(self):
        self.weight_projects()
        a = [self.paper(1, f"SiC films {i}") for i in range(4)]
        b = [self.paper(2, f"SiC TCAD devices {i}") for i in range(4)]
        c = [self.paper(3, f"SiC MOSFET contacts {i}") for i in range(4)]
        rows = self.check_order([a[3], b[3], c[3], a[2], b[2], a[1], c[2], b[1], a[0]])
        self.assertEqual([row["score"] for row in rows[:3]], [2, 4, 4])
        self.assertIn("项目均衡", rows[0]["reason"])
        self.assertFalse(any("reason" in row for row in s.visible(self.c, 1).values()))

    def test_one_busy_journal_cannot_remove_other_projects_before_balancing(self):
        self.weight_projects()
        first = self.paper(1, "SiC transport")
        second = self.paper(2, "SiC devices")
        busy = [self.paper(3, f"SiC interfaces {i}") for i in range(12)]
        self.check_order([first, second, busy[-1]])

    def test_weight_cannot_bridge_three_points(self):
        self.weight_projects()
        weaker = self.paper(1, "SiC contacts", excerpt="TCAD", evidence="论文摘要")
        strong = self.paper(3, "SiC TCAD MOSFET devices", age=14)
        rows = self.check_order([strong, weaker])
        self.assertEqual([row["score"] for row in rows], [6, 3])

    def test_weaker_unclassified_hit_cannot_take_a_share(self):
        self.weight_projects()
        papers = [self.paper(2, f"SiC contacts {i}") for i in range(5)]
        s.put(self.c, dict(type="paper", title="Unclassified hit", excerpt="SiC",
                           evidence="论文摘要"), 0, "manual")
        self.check_order(papers[::-1])

    def test_equal_scores_cannot_cross_the_recent_window(self):
        self.weight_projects()
        self.paper(1, "SiC TCAD MOSFET films", age=15)
        strong = self.paper(3, "SiC TCAD MOSFET devices", age=14)
        rows = self.check_order([strong])
        self.assertEqual(rows[0]["score"], 6)

    def test_negative_reader_feedback_blocks_an_otherwise_eligible_promotion(self):
        self.weight_projects()
        self.c.execute("UPDATE switches SET enabled=0 WHERE code IN ('semantic','adaptive')")
        marked = self.paper(1, "Hydrogen embrittlement in metals")
        candidate = self.paper(1, "Hydrogen embrittlement in SiC MOSFET contacts")
        other = self.paper(3, "TCAD analysis of SiC interfaces")
        self.check_order([candidate])
        s.mark_reading(self.c, 1, marked, "read")
        s.rate_paper(self.c, 1, marked, 2)
        rows = self.check_order([other, candidate])
        self.assertEqual([row["score"] for row in rows], [4, 2])
        self.assertNotIn("项目均衡", rows[1]["reason"])

    def configure_overlap(self):
        self.c.executemany("UPDATE research_projects SET terms=? WHERE id=?", [
            (s.pack(["界面热导", "SiC"]), 1), (s.pack(["声子输运", "GPUMD"]), 2),
            (s.pack(["器件自热", "TCAD"]), 3)])
        self.topic["any"] = ["声子输运"]

    def test_localized_device_heat_is_related_without_moving_feedback(self):
        self.configure_overlap()
        heating = self.paper(2, "GaN high-electron-mobility transistors under localized heating: phonon transport")
        generic = self.paper(2, "Phonon transport in GaN films under localized heating")
        broad = self.paper(2, "Phonon transport in SiC")
        untrusted = self.paper(2, "Phonon transport in GaN HEMTs", evidence="联网检索",
                               excerpt="HEMTs with localized heating")
        ranking = editor.Ranking(self.c, 1, s.visible(self.c, 1))
        self.assertEqual(ranking.groups.by_doc[heating], 2)
        self.assertEqual(ranking.groups.related, {heating: [3]})
        self.assertNotIn(heating, ranking.groups.subset(3))
        self.assertIn(heating, ranking.groups.subset(2))
        self.assertEqual(ranking.bonus(heating), 0.5)
        self.check_order([heating, untrusted, broad, generic])
        self.c.commit()
        research_projects.assign(self.c, heating, 0)
        ranking = editor.Ranking(self.c, 1, s.visible(self.c, 1))
        self.assertEqual(ranking.groups.by_doc[heating], 0)
        self.assertNotIn(heating, ranking.groups.related)
        self.assertEqual(ranking.bonus(heating), 0)

    def test_distinct_topics_can_link_multiple_projects_but_only_boost_once(self):
        self.configure_overlap()
        doc = self.paper(2, "Phonon transport, GPUMD and TBC", evidence="论文摘要",
                         excerpt="Localized heating in HEMTs.")
        ranking = editor.Ranking(self.c, 1, s.visible(self.c, 1))
        self.assertEqual(ranking.groups.by_doc[doc], 2)
        self.assertEqual(ranking.groups.related[doc], [1, 3])
        self.assertEqual(ranking.bonus(doc), 0.5)
        with patch.object(editor, "feedback_signals", return_value={doc: (-0.2, ["negative"])}):
            self.assertEqual(editor.Ranking(self.c, 1, s.visible(self.c, 1)).bonus(doc), -0.2)
        self.c.execute("UPDATE switches SET enabled=0 WHERE code='semantic'")
        self.assertEqual(editor.Ranking(self.c, 1, s.visible(self.c, 1)).bonus(doc), 0)

    def test_same_concept_in_different_projects_is_not_cross_project_evidence(self):
        self.c.executemany("UPDATE research_projects SET terms=? WHERE id=?", [
            (s.pack(["界面热导"]), 1), (s.pack(["TBC"]), 2)])
        doc = self.paper(1, "Thermal boundary conductance in SiC")
        ranking = editor.Ranking(self.c, 1, s.visible(self.c, 1))
        self.assertEqual(ranking.groups.by_doc[doc], 0)
        self.assertNotIn(doc, ranking.groups.related)
        self.assertEqual(ranking.bonus(doc), 0)
