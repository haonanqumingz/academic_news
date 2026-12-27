"""Synthetic marks and in-memory issues only."""

import datetime as dt
import json
import sqlite3
import unittest
from copy import deepcopy
from unittest.mock import patch

from labbrief import store as s
from labbrief.recommendations import adaptive_weights as adaptive

NOW = dt.datetime(2026, 9, 5, 12, tzinfo=s.CN)


def stamp(days=0, hour=11):
    return (NOW - dt.timedelta(days=days)).replace(hour=hour).isoformat()


def paper(title="SiC", mark="", *, age=0, rating=0, **fields):
    marks = {mark: stamp(age)} if mark else {}
    if rating:
        marks.update(read=stamp(age), rated=stamp(age))
    return dict(type="paper", topic="paper", title=title, activity=marks, rating=rating) | fields


class AdaptiveWeightsTests(unittest.TestCase):
    def setUp(self):
        clock = patch.object(s, "now", return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)
        self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row
        self.c.execute("CREATE TABLE editions(uid,kind,created,period,entries)")

    def issue(self, ids, *, created=None, journal="", source="", uid=1, kind="daily"):
        entries = [dict(id=i, type="paper", topic="paper", journal=journal, source=source) for i in ids]
        self.c.execute("INSERT INTO editions VALUES(?,?,?,?,?)", (
            uid, kind, created or stamp(1), "2026-09-04", json.dumps(entries)))

    def test_threshold_aliases_and_undo_also_apply_after_excluding_the_candidate(self):
        items = {1: paper("SiC thermal transport", "read", source="个人收录"),
                 2: paper("碳化硅热输运", "read"),
                 3: paper("热传输热输运", "read", private=True),
                 4: paper("Thermal transport in silicon"),
                 5: paper("SiC thermal transport", "read", wx=True),
                 6: paper("Thermal transport", "read", topic="ai")}
        before = deepcopy(items)
        self.assertEqual(adaptive.report(self.c, items), dict(
            days=84, topicSamples=3, sourceSamples=0, sources=[],
            topics=[dict(name="thermal transport", bonus=0.8, ids=[3, 2, 1], positive=3, negative=0)]))
        self.assertEqual(adaptive.signals(self.c, items), {4: (0.8, ["方向 thermal transport +0.8（3 篇）"])})
        self.assertEqual(before, items)
        items[3]["activity"].clear()
        self.assertEqual(adaptive.signals(self.c, items), {})
        self.assertEqual(adaptive.report(self.c, items)["topicSamples"], 2)

    def test_time_bands_use_the_winning_action_not_the_latest_timestamp(self):
        items = {1: paper("Diamond", rating=5),
                 2: paper("Diamond", "save", age=27),
                 3: paper("Diamond", "dismiss", age=28),
                 4: paper("Diamond", "want", age=83),
                 5: paper("Diamond", "read", age=84),
                 6: paper("Diamond", rating=3),
                 7: paper("Diamond", activity={"want": stamp(hour=13)}),
                 8: paper("Diamond", activity={"read": stamp(100), "save": stamp()}),
                 9: paper("Diamond", activity={"read": stamp(100), "rated": stamp()}, rating=5),
                 10: paper("Diamond")}
        # 4 + 1 - 1.5 + 1 + 4 = 8.5, divided by 2 * (5 + 3).
        row, = adaptive.report(self.c, items)["topics"]
        self.assertEqual(row, dict(name="Diamond", bonus=0.5, ids=[9, 1, 2, 3, 4], positive=4, negative=1))
        result = adaptive.signals(self.c, items)
        self.assertEqual(result[10][0], 0.5)
        self.assertEqual(result[3][0], 0.7)
        self.assertEqual(result[1][0], 0.3)
        items[1]["activity"]["dismiss"] = stamp()
        self.assertEqual(adaptive.signals(self.c, items)[10][0], 0.1)

    def test_only_specific_topics_and_one_representative_per_overlapping_family(self):
        items = {i: paper("4H-SiC MOSFET and SOI devices", "dismiss") for i in range(1, 5)}
        self.assertEqual(adaptive.report(self.c, items)["topics"], [])
        for i in range(5, 8):
            items[i] = paper("Laser spectroscopy", "want")
        items[8] = paper("Laser spectroscopy")
        items[9] = paper("4H-SiC MOSFET")
        self.assertEqual([r["name"] for r in adaptive.report(self.c, items)["topics"]], ["Laser spectroscopy"])
        self.assertEqual(adaptive.signals(self.c, items), {8: (0.5, ["方向 Laser spectroscopy +0.5（3 篇）"])})

    def test_complete_technical_phrase_does_not_boost_a_shared_prefix(self):
        items = {i: paper("Thermal boundary conductance " + tail, "read")
                 for i, tail in enumerate(("in silicon", "across a junction", "in quartz"), 1)}
        items[4] = paper("Thermal boundary resistance in diamond")
        items[5] = paper("Thermal boundary conductance in diamond")
        self.assertEqual([r["name"] for r in adaptive.report(self.c, items)["topics"]],
                         ["Thermal boundary conductance"])
        self.assertEqual(set(adaptive.signals(self.c, items)), {5})

    def test_most_positive_and_most_negative_each_apply_only_once(self):
        items = {i: paper("Diamond", rating=5) for i in range(1, 4)}
        items.update({i: paper("Copper", "read") for i in range(4, 7)})
        items.update({i: paper("Nickel", rating=1) for i in range(7, 10)})
        items.update({i: paper("Silver", "dismiss") for i in range(10, 13)})
        items[20] = paper("Copper and Diamond and Nickel and Silver")
        items[21] = paper("Copper and Diamond")
        result = adaptive.signals(self.c, items)
        self.assertEqual(result[20], (0.0, ["方向 Diamond +1.0（3 篇）", "方向 Nickel −1.0（3 篇）"]))
        self.assertEqual(result[21][0], 1.0)

    def test_balanced_group_still_has_leave_one_out_evidence(self):
        items = {i: paper("Diamond", "read" if i < 3 else "dismiss") for i in range(1, 5)}
        items[5] = paper("Diamond")
        row, = adaptive.report(self.c, items)["topics"]
        self.assertEqual((row["bonus"], row["positive"], row["negative"]), (0.0, 2, 2))
        result = adaptive.signals(self.c, items)
        self.assertEqual(result[1][0], -0.3)
        self.assertEqual(result[4][0], 0.3)
        self.assertEqual(result[5][0], 0.0)

    def test_source_needs_the_winning_action_after_the_first_real_daily_recommendation(self):
        items = {1: paper(activity={"read": stamp(2), "save": stamp()}),
                 2: paper(activity={"read": stamp(2), "rated": stamp()}, rating=5),
                 3: paper(mark="dismiss"), 4: paper(mark="want"), 5: paper(mark="read"),
                 6: paper(rating=3), 7: paper(mark="share"), 8: paper(),
                 9: paper(journal="JOURNAL A", source="Feed"),
                 10: paper(journal="Current journal", source="Journal A")}
        self.issue(range(1, 9), uid=2, created=stamp(5), journal="Private other user")
        self.issue(range(1, 9), kind="weekly", created=stamp(4), journal="Weekly")
        self.issue(range(1, 9), created=stamp(84), journal="Outside")
        self.issue([1, 2, 2, 3, 4, 5, 6, 7, 8, 99], journal="Journal A", source="Feed")
        self.issue(range(1, 9), created=stamp(hour=9), journal="Reprint")
        report = adaptive.report(self.c, items)
        self.assertEqual((report["topicSamples"], report["sourceSamples"]), (5, 4))
        self.assertEqual(report["sources"], [dict(
            name="Journal A", recommended=8, ids=[5, 4, 3, 2], positive=3, negative=1, bonus=0.2)])
        self.assertEqual(adaptive.signals(self.c, items), {9: (0.2, ["期刊来源 Journal A +0.2（4 篇）"])})
        items[2]["activity"].pop("rated")
        items[3]["activity"].clear()
        self.assertEqual(adaptive.report(self.c, items)["sourceSamples"], 2)
        self.assertEqual(adaptive.signals(self.c, items), {})

    def test_source_fallback_ignores_manual_labels_and_private_paths(self):
        items = {i: paper(mark="save", source="Feed") for i in range(1, 4)}
        self.issue(items, source="Feed")
        items[4] = paper(source="feed")
        for i, label in enumerate(("RIS", "手动", "个人收录", "RIS 导入", "未注明来源", "Manual",
                                   "Import", "组内分享", "https://example.com/private", r"C:\Private\File"), 1):
            group = {10 * i + j: paper(mark="read", source=label) for j in range(3)}
            items.update(group)
            self.issue(group, source=label)
        report = adaptive.report(self.c, items)
        self.assertEqual((report["topicSamples"], report["sourceSamples"]), (33, 3))
        self.assertEqual([row["name"] for row in report["sources"]], ["Feed"])
        self.assertEqual(adaptive.signals(self.c, items), {4: (0.1, ["期刊来源 Feed +0.1（3 篇）"])})

    def test_source_uses_exact_issue_time_and_decay_of_feedback_not_issue(self):
        self.issue([1, 2], created=stamp(hour=10), source="News")
        self.issue([3, 4, 5], created=stamp(83, 9), source="News")
        items = {1: paper(activity={"read": stamp(hour=9)}),
                 2: paper(mark="read"), 3: paper(mark="read", age=28),
                 4: paper(mark="read", age=83), 5: paper(mark="read", age=27),
                 6: paper(source="News")}
        # 3 + 1.5 + 1.5 + 3 = 9, divided by 4 * (4 + 3).
        self.assertEqual(adaptive.report(self.c, items)["sources"], [dict(
            name="News", ids=[2, 5, 3, 4], recommended=5, positive=4, negative=0, bonus=0.3)])
        self.assertEqual(adaptive.signals(self.c, items)[6][0], 0.3)

    def test_combined_adjustment_is_clamped_in_both_directions(self):
        self.issue(range(12), journal="Journal A")
        for rating, sign in ((5, 1), (1, -1)):
            with self.subTest(rating=rating):
                items = {i: paper("Diamond", rating=rating, journal="Journal A") for i in range(12)}
                items[12] = paper("Diamond", journal="Journal A")
                report = adaptive.report(self.c, items)
                self.assertEqual(report["topics"][0]["bonus"], 1.6 * sign)
                self.assertEqual(report["sources"][0]["bonus"], 0.8 * sign)
                result = adaptive.signals(self.c, items)
                self.assertEqual(result[12][0], 2.0 * sign)
                self.assertEqual(len(result[12][1]), 2)
                self.assertTrue(all("11 篇" in reason for reason in result[1][1]))


if __name__ == "__main__":
    unittest.main()
