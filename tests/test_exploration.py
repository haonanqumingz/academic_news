"""A small, local exploration slot must never bypass filters or expand an issue."""

import datetime as dt
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from labbrief import editions, store as s
from labbrief.recommendations import editor, research_projects


class Exploration(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.multiple(s, DATA=home, DB=home / "local.sqlite3", PERSONAL=True, DEMO=False))
        stack.enter_context(patch("labbrief.llm.load_config", return_value=None))
        stack.enter_context(patch("requests.sessions.Session.send", side_effect=AssertionError("offline")))
        s.init()
        self.c = stack.enter_context(s.db())
        self.pref = s.rules(self.c, 1)
        self.topic = self.pref["topics"]["paper"]
        self.topic.update(any=["diamond", "quartz"], exclude=["electrodes"], preprints=False, limit=5)
        self.today = s.now().date()

    def paper(self, title, age=0, **extra):
        when = (self.today - dt.timedelta(days=age)).isoformat()
        return s.put(self.c, dict(title=title, type="paper", date=when, source="Fixture", **extra), 0, "manual")

    def head(self):
        return [self.paper(f"Quartz thermal transport in film {i}") for i in range(5)][::-1]

    def picks(self, **options):
        return editor.selection(self.c, 1, self.pref, **options)[0]

    def test_last_slot_only_and_reversible_without_touching_archived_copy(self):
        research_projects.save(self.c, 0, "Private topic", ["diamond"])
        self.paper("Diamond crystallography")
        other = self.paper("Diamond scattering")
        normal = self.head()
        selected, reject = editor.selection(self.c, 1, self.pref)
        self.assertEqual([p["id"] for p in selected], normal[:4] + [other])
        self.assertEqual([i for i, p in enumerate(selected) if p.get("exploration")], [4])
        self.assertIn("科研项目", selected[-1]["exploration"])
        self.assertNotIn(other, reject)
        self.assertIn(normal[-1], reject)
        editions.record(self.c, 1, "daily", s.now(), selected, "web")
        self.c.execute("UPDATE switches SET enabled=0 WHERE code='explore'")
        self.assertEqual([p["id"] for p in self.picks()], normal)
        archive = editions.read(self.c, 1, self.today.isoformat(), "daily")
        self.assertEqual(archive["entries"][-1]["exploration"], selected[-1]["exploration"])
        self.assertNotIn("Private topic", str(archive))
        self.assertNotIn("exploration", s.visible(self.c, 1)[other])

    def test_new_subscription_term_without_projects_and_no_displacement_of_short_lists(self):
        other = self.paper("Diamond vacancies")
        normal = self.head()
        self.assertIn("关注词", self.picks()[-1]["exploration"])
        self.topic["limit"] = 4
        self.assertEqual([p["id"] for p in self.picks()], normal[:4])
        self.topic["limit"] = 6
        self.assertEqual([p["id"] for p in self.picks()], normal + [other])
        self.assertFalse(any("exploration" in p for p in self.picks()))

    def test_never_resurfaces_filtered_seen_negative_or_stale_alternatives(self):
        self.paper("Diamond electrodes")
        self.paper("Diamond preprint", preprint=True)
        self.paper("Diamond thermal response", age=7)
        self.paper("Thin film deposition")
        omit = self.paper("Diamond diffusion")
        read = self.paper("Diamond transport")
        dismissed = self.paper("Diamond vacancy density")
        old = self.paper("Diamond vacancy migration")
        normal = self.head()
        s.mark_reading(self.c, 1, read, "read")
        s.mark_reading(self.c, 1, dismissed, "dismiss")
        yesterday = s.now() - dt.timedelta(days=1)
        editions.record(self.c, 1, "daily", yesterday, [s.visible(self.c, 1)[old]], "web")
        self.assertEqual([p["id"] for p in self.picks(omit={omit})], normal)
        self.assertFalse(any("exploration" in p for p in self.picks(omit={omit})))

    def test_negative_signal_and_smart_picks_remain_protected(self):
        other = self.paper("Diamond vacancies")
        normal = self.head()
        items = s.visible(self.c, 1)
        ranking = editor.Ranking(self.c, 1, items)
        ranking.semantic[other] = (-0.8, ["negative"])
        self.assertEqual([p["id"] for p in self.picks(items=items, ranking=ranking)], normal)
        self.pref["smart_curate"] = True
        with patch("labbrief.recommendations.editor.get_curation", return_value={"picked": [{"id": i} for i in normal]}):
            self.assertEqual([p["id"] for p in self.picks()], normal)

    def test_saved_last_slot_is_protected(self):
        self.paper("Diamond vacancies")
        normal = self.head()
        s.activity(self.c, 1, normal[-1], "save")
        ranking = editor.Ranking(self.c, 1, s.visible(self.c, 1))
        ranking.feedback.clear()  # Isolate the protected slot from the basic topic bonus.
        self.assertEqual([p["id"] for p in self.picks(ranking=ranking)], normal)

    def test_exploration_keeps_stronger_or_more_recent_shortlists(self):
        other = self.paper("Diamond vacancies")
        normal = self.head()
        items = s.visible(self.c, 1)
        ranking = editor.Ranking(self.c, 1, items)
        ranking.feedback.update({doc: (3, ["positive"]) for doc in normal})
        self.assertEqual([p["id"] for p in self.picks(items=items, ranking=ranking)], normal)

        ranking.feedback.clear()
        for doc in normal:
            items[doc]["date"] = (self.today - dt.timedelta(days=6)).isoformat()
        items[other]["date"] = (self.today - dt.timedelta(days=25)).isoformat()
        self.assertEqual([p["id"] for p in self.picks(items=items, ranking=ranking)], normal)

    def test_equivalent_phrases_are_not_a_new_direction(self):
        self.topic["any"] = ["thermal boundary conductance", "界面热导"]
        self.paper("界面热导的测量方法")
        for i in range(5):
            self.paper(f"Thermal boundary conductance in film {i}")
        self.assertFalse(any(p.get("exploration") for p in self.picks()))
