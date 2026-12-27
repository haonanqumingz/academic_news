"""Synthetic papers only. Reading feedback requires neither Zotero nor a database."""

import datetime as dt
import unittest
from copy import deepcopy

from labbrief.recommendations import reading_feedback as feedback

STAMP = "2026-09-05T08:00:00+08:00"


def paper(title, *marks, **fields):
    return dict(type="paper", topic="paper", title=title, activity=dict.fromkeys(marks, STAMP)) | fields


def totals(**values):
    return dict(saved=0, wanted=0, read=0, dismissed=0, positive=0, neutral=0, negative=0) | values


class ReadingFeedbackTests(unittest.TestCase):
    def test_marks_apply_immediately_and_can_be_undone(self):
        items = {1: paper("Silicon carbide thermal conductivity"), 2: paper("碳化硅热导率")}
        activity = items[1]["activity"]
        for mark, weight, label in [("save", 1, "收藏"), ("want", 2, "想读"), ("read", 3, "已读")]:
            with self.subTest(mark=mark):
                activity[mark] = STAMP
                before = deepcopy(items)
                self.assertEqual(feedback.signals(items), {2: (weight, [label + " · 主题 thermal conductivity"])})
                self.assertEqual(items, before)
                activity.pop(mark)
                self.assertEqual(feedback.signals(items), {})

    def test_overlapping_matches_do_not_stack_or_reward_the_source_paper(self):
        fields = dict(authors="Alex Lee; Alex Lee", journal="Test Journal")
        items = {1: paper("SiC SiC MOSFETs avalanche", "save", "want", **fields),
                 2: paper("SiC MOSFET avalanche devices", **fields)}
        self.assertEqual(feedback.counts(items), totals(wanted=1))
        result = feedback.signals(items)
        self.assertEqual(result, {2: (2, ["想读 · 主题 MOSFET avalanche"])})
        items[2]["activity"] = {"save": STAMP, "read": STAMP}
        items[3] = paper("SiC thermal conductivity")
        self.assertEqual(feedback.counts(items), totals(wanted=1, read=1))
        result = feedback.signals(items)
        self.assertEqual(result[1], (3, ["已读 · 主题 MOSFET avalanche"]))
        self.assertEqual(result[2], (2, ["想读 · 主题 MOSFET avalanche"]))
        self.assertEqual(result[3], (1, ["已读 · 主题 SiC（多篇支持）"]))

    def test_support_uses_different_papers_and_never_the_candidate(self):
        items = {1: paper("热导率研究", "save"),
                 2: paper("Thermal conductivity of carbon", "save"),
                 3: paper("导热系数模拟")}
        result = feedback.signals(items)
        self.assertEqual(result[1][0], 1)
        self.assertEqual(result[2][0], 1)
        self.assertEqual(result[3], (2, ["收藏 · 主题 thermal conductivity（多篇支持）"]))

    def test_authors_and_journals_require_exact_matches(self):
        items = {1: paper("Alpha", "read", authors="Smith, Alex；王小明", journal="Example Letters"),
                 2: paper("Beta", authors="ALEX SMITH"),
                 3: paper("Gamma", authors="Smith; Jane Smith", journal="Example"),
                 4: paper("Delta", authors="王小明"),
                 5: paper("Zeta", journal="Example Letters")}
        author = (1, ["已读 · 同作者"])
        self.assertEqual(feedback.signals(items), {2: author, 4: author})
        items[6] = paper("Epsilon", "read", authors="Alex Smith", journal="EXAMPLE LETTERS")
        result = feedback.signals(items)
        self.assertEqual(result[2], (2, ["已读 · 同作者（多篇支持）"]))
        self.assertEqual(result[5], (1, ["已读 · 同期刊（多篇支持）"]))
        self.assertNotIn(3, result)

    def test_ignore_unrelated_activities_nonpapers_and_generic_words(self):
        items = {1: paper("SiC", "share"), 2: paper("SiC", "read", wx=True),
                 3: paper("SiC", "save", topic="ai"), 4: paper("SiC", "want", type="news"),
                 5: paper("SiC"), 6: paper("Sicily study of devices", "save"),
                 7: paper("SiC study of devices"), 8: paper("材料的研究", "read"),
                 9: paper("材料的应用")}
        self.assertEqual(feedback.counts(items), totals(saved=1, read=1))
        self.assertEqual(feedback.signals(items), {})
        items[5]["activity"]["want"] = STAMP
        # Sharing contributes no feedback, but shared papers can still be recommended.
        match = (1, ["想读 · 主题 SiC"])
        self.assertEqual(feedback.signals(items), {1: match, 7: match})

    def test_private_metadata_and_locations_are_never_explanations(self):
        items = {1: paper("Private manuscript on SiC", "read", private=True, authors="Example Person"),
                 2: paper("Silicon carbide", authors="Example Person"),
                 3: paper(r"C:\private\manuscript\Diamond.pdf", "read"),
                 4: paper("/home/example/Sapphire.pdf", "want"),
                 5: paper("Diamond and sapphire")}
        self.assertEqual(feedback.signals(items), {2: (1, ["已读 · 主题 SiC"])})

    def test_recent_limit_uses_latest_mark_timestamp_and_strongest_weight(self):
        items = {i: paper("Generic", "save") for i in range(1, 100)}
        items[100] = paper("SiC heat transfer", activity={"read": "2025-01-01", "save": "2026-12-01"})
        items[101] = paper("Phonons", activity={"want": "2026-08-01", "share": "2026-12-02"})
        items[102] = paper("SiC heat transfer and phonons")
        self.assertEqual(feedback.counts(items), totals(saved=99, read=1))
        self.assertEqual(feedback.signals(items)[102], (3, ["已读 · 主题 heat transfer"]))

    def test_stars_override_read_and_dismissal_overrides_stars_until_undone(self):
        source = paper("Heat transfer in SiC", "read", "save", "rated")
        items = {1: source, 2: paper("Heat transfer in diamond")}
        for stars, weight in enumerate((-4, -2, 0, 3, 4), 1):
            with self.subTest(stars=stars):
                source["rating"] = stars
                category = "negative" if stars < 3 else "positive" if stars > 3 else "neutral"
                self.assertEqual(feedback.counts(items), totals(**{category: 1}))
                expected = {2: (weight, [f"{stars} 星 · 主题 Heat transfer"])} if weight else {}
                self.assertEqual(feedback.signals(items), expected)
        source["activity"]["dismiss"] = STAMP
        self.assertEqual(feedback.counts(items), totals(dismissed=1))
        self.assertEqual(feedback.signals(items), {2: (-3, ["不感兴趣 · 主题 Heat transfer"])})
        source["activity"].pop("dismiss")
        self.assertEqual(feedback.signals(items)[2][0], 4)
        source["activity"].pop("rated")
        self.assertEqual(feedback.signals(items)[2][0], 3)
        source["activity"].pop("read")
        self.assertEqual(feedback.signals(items)[2][0], 1)

    def test_invalid_rating_or_missing_read_or_timestamp_cannot_vote(self):
        items = {1: paper("Temperature", "rated", rating=1),
                 2: paper("Temperature", "read", rating=1),
                 3: paper("Temperature", "read", "rated", rating=True),
                 4: paper("Temperature", "read", "rated", rating="2"),
                 5: paper("Temperature", "read", "rated", rating=6),
                 6: paper("Temperature", "read", "rated", rating=0),
                 7: paper("Temperature", "rated", "read", wx=True, rating=1),
                 8: paper("Temperature", "dismiss", type="news")}
        self.assertEqual(feedback.counts(items), totals(read=5))

    def test_negative_topics_do_not_penalize_the_whole_domain_or_venue(self):
        fields = dict(authors="Jordan Lee", journal="Example Letters")
        items = {1: paper("Thermal conductivity of SiC devices", "dismiss", **fields),
                 2: paper("SiC devices for optics", **fields),
                 3: paper("Carbon diffusion", **fields),
                 4: paper("碳化硅热导率研究"),
                 5: paper("Thermal conductivity of diamonds")}
        self.assertEqual(feedback.signals(items), {
            4: (-3, ["不感兴趣 · 主题 thermal conductivity"]),
            5: (-3, ["不感兴趣 · 主题 Thermal conductivity"]),
        })
        items[6] = paper("SiC photonics", "read", "rated", rating=5)
        result = feedback.signals(items)
        self.assertEqual(result[2][0], 1)
        self.assertEqual(result[4], (-3, ["不感兴趣 · 主题 thermal conductivity"]))

    def test_mixed_votes_cancel_once_per_document_and_exclude_self(self):
        items = {1: paper("Heat transfer and phonons", "read", "save", "rated", rating=5),
                 2: paper("Heat transfer and phonon effects", "read", "rated", rating=1),
                 3: paper("Heat transfer and phonons in silicon")}
        result = feedback.signals(items)
        self.assertEqual(result[1][0], -4)
        self.assertEqual(result[2][0], 4)
        self.assertEqual(result[3][0], 0)
        self.assertEqual(len(result[3][1]), 2)
        items[4] = paper("Heat transfer", "want")
        self.assertEqual(feedback.signals(items)[3][0], 2)
        items[5] = paper("Phonon scattering", "dismiss")
        # A lone shared word must not override the more specific phrase votes.
        self.assertEqual(feedback.signals(items)[3][0], 2)
        items[5] = paper("Heat transfer in SiC", "dismiss")
        self.assertEqual(feedback.signals(items)[3][0], -1)

    def test_domain_bigrams_cannot_downrank_other_mosfet_topics(self):
        for material in ("SiC", "SOI", "4H-SiC"):
            with self.subTest(material=material):
                items = {1: paper(f"{material} MOSFET avalanche reliability", "dismiss"),
                         2: paper(f"{material} thermal boundary resistance", "read", "rated", rating=5),
                         3: paper(f"{material} MOSFET self heating"),
                         4: paper(f"{material} MOSFETs: low frequency noise"),
                         5: paper(f"{material} MOSFET avalanche degradation")}
                result = feedback.signals(items)
                self.assertEqual(result[3][0], 1)
                self.assertEqual(result[4][0], 1)
                self.assertEqual(result[5][0], -3)
                self.assertIn("不感兴趣 · 主题 MOSFET avalanche", result[5][1])

    def test_conflicts_explain_the_specific_votes_used_to_resolve_them(self):
        items = {1: paper("SiC photonics", "read", "rated", rating=5),
                 2: paper("Heat transfer", "want"),
                 3: paper("Heat transfer", "dismiss"),
                 4: paper("Heat transfer in SiC")}
        self.assertEqual(feedback.signals(items)[4], (-1, [
            "想读 · 主题 Heat transfer", "不感兴趣 · 主题 Heat transfer"
        ]))

    def test_full_rating_requires_a_specific_match(self):
        # With the old ranker all four candidates scored +4 for the five-star vote.
        items = {1: paper("Thermal boundary conductance in bonded SiC films", "read", "rated", rating=5),
                 2: paper("Thermal boundary conductance in diamond"),
                 3: paper("Bonded polymer networks"), 4: paper("Optical absorption of films"),
                 5: paper("SiC photodetectors")}
        self.assertEqual(feedback.signals(items), {
            2: (4, ["5 星 · 主题 Thermal boundary conductance"]), 5: (1, ["5 星 · 主题 SiC"])})
        items[1]["rating"] = 1
        self.assertEqual(feedback.signals(items), {2: (-4, ["1 星 · 主题 Thermal boundary conductance"])})

    def test_generic_film_descriptions_are_not_a_research_direction(self):
        items = {1: paper("Optical absorption in thin films", "dismiss"),
                 2: paper("Thermal conductivity of thin films"), 3: paper("Strain in bonded films")}
        self.assertEqual(feedback.signals(items), {})
        items[1] = paper("Optical response of diamond films", "read", "rated", rating=5)
        items[2] = paper("Thermal conductivity of diamond films")
        self.assertEqual(feedback.signals(items)[2][0], 1)

    def test_missing_author_and_venue_are_not_shared_preferences(self):
        fields = {"authors": "Unknown Author", "journal": "Unknown journal"}
        items = {1: paper("Cosmology", "read", **fields), 2: paper("Catalysis", "want", **fields),
                 3: paper("Transistors", **fields)}
        self.assertEqual(feedback.signals(items), {})

    def test_shared_material_does_not_cancel_opposing_specific_topics(self):
        items = {1: paper("SiC optical absorption in films", "read", "rated", rating=5),
                 2: paper("Thermal boundary conductance of diamond", "read", "rated", rating=1),
                 3: paper("Thermal boundary conductance in SiC films"),
                 4: paper("Optical absorption in diamond"), 5: paper("SiC radiation dosimetry")}
        signals = feedback.signals(items)
        self.assertEqual([signals[d][0] for d in (3, 4, 5)], [-4, 4, 1])

    def test_specific_phrase_beats_a_higher_rating_on_a_domain_word(self):
        items = {1: paper("SiC thermoelectric films", "read", "rated", rating=5),
                 2: paper("Phonon scattering in silicon", "read", "rated", rating=4),
                 3: paper("Phonon scattering in SiC"), 4: paper("SiC photodetectors"),
                 5: paper("Phonon lifetime in graphene")}
        signals = feedback.signals(items)
        self.assertEqual(signals[3], (3, ["4 星 · 主题 Phonon scattering"]))
        self.assertEqual([signals[d][0] for d in (4, 5)], [1, 1])

    def test_overlapping_prefix_does_not_erase_distinct_preferences(self):
        items = {1: paper("Thermal boundary conductance in diamond", "read", "rated", rating=5),
                 2: paper("Thermal boundary resistance in quartz", "read", "rated", rating=1),
                 3: paper("Thermal boundary conductance of polymers"),
                 4: paper("Thermal boundary resistance of ceramics"), 5: paper("Thermal boundary scattering")}
        signals = feedback.signals(items)
        self.assertEqual([signals[d][0] for d in (3, 4, 5)], [4, -4, 0])

    def test_repeated_votes_outweigh_one_opponent_without_increasing_the_bonus(self):
        items = {1: paper("Laser spectroscopy", "read"),
                 2: paper("Laser spectroscopy", "read"),
                 3: paper("Laser spectroscopy", "read", "rated", rating=1),
                 4: paper("Laser spectroscopy experiment")}
        self.assertEqual(feedback.signals(items)[4][0], 2)
        items[5] = paper("Laser spectroscopy", "read")
        self.assertEqual(feedback.signals(items)[4][0], 3)
        for i in (1, 2, 5):
            items[i]["activity"] = {"dismiss": STAMP}
        items[3]["rating"] = 5
        self.assertEqual(feedback.signals(items)[4][0], -3)

    def test_ratings_and_dismissal_refresh_the_window_including_neutral_ratings(self):
        items = {i: paper("Generic", "save") for i in range(100)}
        items[100] = paper("Diamond vacancies", rating=3, activity={"read": "2024-01-01", "rated": "2026-12-01"})
        items[101] = paper("Diamond vacancies", rating=1, activity={"read": "2024-01-01", "rated": "2026-12-02"})
        items[102] = paper("Diamond vacancies", activity={"want": "2024-01-01", "dismiss": "2026-12-03"})
        items[103] = paper("Diamond vacancies", rating=5, activity={"read": "2024-01-01", "rated": "2026-12-04"})
        items[104] = paper("Diamond vacancies")
        self.assertEqual(feedback.counts(items), totals(saved=96, negative=1, positive=1, neutral=1, dismissed=1))
        self.assertEqual(feedback.signals(items)[104][0], -3)


class ReadingProfileTests(unittest.TestCase):
    today = dt.date(2026, 9, 5)

    def test_beijing_windows_include_today_and_compare_equal_previous_days(self):
        for days in (7, 28, 84):
            with self.subTest(days=days):
                def stamp(age):
                    return (self.today - dt.timedelta(days=age)).isoformat()

                items = {i: paper("SiC", activity={"save": stamp(age)})
                         for i, age in enumerate((-1, 0, days - 1, days, 2 * days - 1, 2 * days))}
                items[6] = paper("SiC", activity={"read": "2026-09-04T16:00:00Z"})
                items[7] = paper("SiC", activity={"read": "invalid"})
                items[8] = paper("SiC", activity={"read": "2026-09-05T16:00:00+00:00"})
                report = feedback.profile(items, self.today, days)
                self.assertEqual(report["positive"], [6, 1, 2])
                self.assertEqual(report["previousPositive"], 2)
                expected = dict(name="SiC", ids=[6, 1, 2], previousIds=[3, 4], weight=5)
                self.assertEqual(report["topics"], [expected])
                self.assertEqual(report["rising"], [expected])
        for bad in (0, 1, 14, 7.0, "7"):
            with self.assertRaises(ValueError):
                feedback.profile({}, self.today, bad)
        self.assertEqual(feedback.local_time("2026-09-05T00:00:00").isoformat(), "2026-09-05T00:00:00+08:00")
        self.assertIsNone(feedback.local_time(None))
        self.assertIsNone(feedback.local_time("9999-12-31T23:59:00Z"))

    def test_effective_mark_date_is_independent_of_recency_and_restores_old_state(self):
        old = "2026-08-29T12:00:00+08:00"
        items = {1: paper("SiC", activity={"save": STAMP, "read": old}),
                 2: paper("SiC", activity={"want": old, "save": STAMP}),
                 3: paper("SiC", activity={"read": old, "rated": STAMP}, rating=5),
                 4: paper("SiC", activity={"read": old, "rated": STAMP, "dismiss": old}, rating=4),
                 5: paper("SiC", "read", "rated", rating=3),
                 6: paper("SiC", "read", "rated", rating=1),
                 7: paper("SiC", "dismiss")}
        before = deepcopy(items)
        report = feedback.profile(items, self.today, 7)
        self.assertEqual(items, before)
        self.assertEqual(report["positive"], [3])
        self.assertEqual(report["neutral"], [5])
        self.assertEqual(report["negative"], [7, 6])
        self.assertEqual(report["topics"], [dict(name="SiC", ids=[3], previousIds=[2, 1], weight=4)])
        self.assertEqual(report["avoided"], [])
        self.assertEqual(report["rising"], [])
        items[4]["activity"].pop("dismiss")
        items[3]["activity"].pop("rated")
        report = feedback.profile(items, self.today, 7)
        self.assertEqual(report["positive"], [4])
        self.assertEqual(report["topics"], [dict(name="SiC", ids=[4], previousIds=[3, 2, 1], weight=3)])

    def test_positive_and_negative_metadata_stay_separate_and_deduplicate(self):
        fields = dict(authors="Smith, Alex; Alex Smith", journal="Example Letters")
        items = {1: paper("SiC SiC 热传输热输运", "save", **fields),
                 2: paper("Thermal transport of silicon carbide", "want", **fields),
                 3: paper("碳化硅热传输", "read", "rated", rating=5, **fields),
                 4: paper("碳化硅热输运", "dismiss", **fields),
                 5: paper("SiC thermal transport", "read", "rated", rating=2, **fields),
                 6: paper("SiC thermal transport", "read", "rated", rating=3, **fields),
                 7: paper("碳化硅热传输", activity={"save": "2026-08-29"}, **fields),
                 8: paper("碳化硅热传输", activity={"dismiss": "2026-08-29"}, **fields)}
        report = feedback.profile(items, self.today, 7)
        positive = dict(ids=[3, 2, 1], previousIds=[7], weight=7)
        self.assertEqual(report["authors"], [dict(name="Alex Smith", **positive)])
        self.assertEqual(report["journals"], [dict(name="Example Letters", **positive)])
        self.assertEqual(report["topics"], [dict(name="thermal transport", **positive), dict(name="SiC", **positive)])
        self.assertEqual(report["rising"], report["topics"])
        self.assertEqual(report["avoided"], [
            dict(name="thermal transport", ids=[5, 4], previousIds=[8], weight=5)
        ])

    def test_window_covers_all_marked_papers_but_ranking_stays_at_100(self):
        items = {i: paper("SiC", "save") for i in range(120)}
        items[0]["activity"] = {"read": "2025-01-01", "save": "2026-09-05T19:00:00+08:00"}
        self.assertEqual(feedback.counts(items), totals(saved=99, read=1))
        report = feedback.profile(items, self.today, 7)
        self.assertEqual(report["positive"], list(range(119, 0, -1)))
        self.assertEqual(report["previousPositive"], 0)
        self.assertEqual(report["topics"][0]["weight"], 119)

    def test_rising_requires_two_papers_and_more_than_the_previous_window(self):
        items = {1: paper("Thermal conductivity", "read"),
                 2: paper("热导率", "read"),
                 3: paper("导热系数", activity={"save": "2026-08-29"}),
                 4: paper("热导率", activity={"save": "2026-08-28"}),
                 5: paper("Silicon carbide", "read")}
        self.assertEqual(feedback.profile(items, self.today, 7)["rising"], [])
        items[6] = paper("碳化硅", "save")
        report = feedback.profile(items, self.today, 7)
        self.assertEqual(report["rising"], [dict(name="SiC", ids=[6, 5], previousIds=[], weight=4)])

    def test_only_visible_papers_and_safe_short_names_are_reported(self):
        items = {1: paper("C:/Private/secret.pdf", "save", authors="Unknown Author", journal="Anonymous"),
                 2: paper("Notes /home/user/private.pdf", "want", authors="Jane /private", journal="/home/test"),
                 3: paper("https://example.org/MyName", "read", authors="王小明@example.org", journal="J" * 200),
                 4: paper("SiC", "share"), 5: paper("SiC", "want", wx=True),
                 6: paper("SiC", "read", topic="ai"), 7: paper("SiC", "save", type="news")}
        report = feedback.profile(items, self.today, 7)
        self.assertEqual(report.pop("positive"), [3, 2, 1])
        self.assertFalse(any(report.values()))
        self.assertFalse(any(feedback.profile({}, self.today, 7).values()))

    def test_full_chinese_phrases_and_bounded_topic_lists(self):
        items = {1: paper("碳化硅MOSFET雪崩击穿可靠性研究", "dismiss"),
                 2: paper("Laser spectroscopy", "read")}
        report = feedback.profile(items, self.today, 7)
        self.assertEqual([row["name"] for row in report["avoided"]], ["雪崩击穿可靠性"])
        self.assertEqual([row["name"] for row in report["topics"]], ["Laser spectroscopy"])
        for index in range(8):
            for offset, mark in enumerate(("read", "want", "dismiss")):
                items[10 + index * 3 + offset] = paper(
                    f"Photonics{index}", mark, authors=f"Alex Smith{index}", journal=f"Journal {index}")
        report = feedback.profile(items, self.today, 7)
        for section, limit in dict(topics=6, avoided=6, rising=4, authors=4, journals=4).items():
            self.assertEqual(len(report[section]), limit)


if __name__ == "__main__":
    unittest.main()
