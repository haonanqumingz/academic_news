"""Regression cases for the personal rule list and the pool given to optional curation."""

import datetime as dt
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from labbrief import editions, store as s
from labbrief.recommendations import editor, research_projects


class RecommendationQuality(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True))
        stack.enter_context(patch("labbrief.llm.load_config", return_value=None))
        stack.enter_context(patch("requests.sessions.Session.send", side_effect=AssertionError("offline")))
        s.init()
        self.c = stack.enter_context(s.db())
        self.pref = s.rules(self.c, 1)
        self.topic = self.pref["topics"]["paper"]
        self.topic.update(any=["SiC", "thermal boundary conductance"], exclude=["optics"], limit=4)

    def add(self, title, age=0, **kw):
        date = (s.now().date() - dt.timedelta(days=age)).isoformat()
        return s.put(self.c, dict(title=title, date=date, type="paper", source="Fixture", **kw), 0, "manual")

    def issue(self, doc, age):
        editions.record(self.c, 1, "daily", s.now() - dt.timedelta(days=age),
                        [s.require_doc(self.c, 1, doc)], "web")

    def check(self, expected, **options):
        for fn in (editor.selection, editor.candidate_pool):
            with self.subTest(fn=fn.__name__):
                rows = fn(self.c, 1, self.pref, **options)[0]
                self.assertEqual([p["id"] for p in rows], expected)

    def test_excluded_abstract_does_not_empty_an_eligible_list(self):
        target = self.add("SiC thermal boundary conductance")
        self.add("SiC optics", excerpt="Abstract", evidence="论文摘要")
        self.check([target])

    def test_broad_hit_with_search_snippet_does_not_fill_a_vacant_slot(self):
        target = self.add("SiC thermal boundary conductance", age=6)
        generic = self.add("SiC color centers", evidence="联网检索", excerpt="A search result.")
        s.put(self.c, dict(topic="paper", type="clue", title="SiC color centers briefing",
                           source="联网检索", evidence="联网检索"), 0, "websearch")
        self.check([target])
        self.assertIn("仅命中辅助词", editor.selection(self.c, 1, self.pref)[1][generic])

    def test_recent_publication_date_is_not_stronger_than_a_specific_title(self):
        target = self.add("SiC thermal boundary conductance", age=6)
        generic = self.add("SiC color centers", journal="Nature")
        self.check([target])
        self.pref["smart_curate"] = True
        picked = {"picked": [{"id": generic}, {"id": target}]}
        with patch.object(editor, "get_curation", return_value=picked):
            self.assertEqual([x["id"] for x in editor.selection(self.c, 1, self.pref)[0]], [target])

    def test_strong_verified_paper_can_outweigh_a_weak_new_title_but_not_forever(self):
        self.topic["any"].append("phonon transmission")
        source = dict(evidence="论文摘要", excerpt="We measured thermal boundary conductance.")
        strong = self.add("SiC thermal boundary conductance and phonon transmission", age=16, **source)
        older = self.add("Thermal boundary conductance in SiC and phonon transmission", age=31, **source)
        recent = self.add("Phonon transmission")
        self.check([strong, recent, older])

    def test_no_core_hit_no_issue_but_confirmed_project_can_supply_context(self):
        research_projects.save(self.c, None, "Interface project", ["SiC", "界面热导"])
        color = self.add("SiC color centers")
        other = self.add("SiC defects at grain boundaries")
        self.check([])
        self.c.commit()
        project = research_projects.save(self.c, None, "Defects", ["SiC", "grain boundaries"])
        self.check([other])
        self.c.commit()
        research_projects.assign(self.c, color, project)
        self.check([other, color])
        self.topic["exclude"] = ["color"]
        self.check([other])

    def test_personal_cached_selection_obeys_current_limit_after_local_ranking(self):
        self.pref["smart_curate"] = True
        self.topic["limit"] = 1
        initial = self.add("SiC thermal boundary conductance")
        preferred = self.add("Thermal boundary conductance of SiC multilayers")
        items = s.visible(self.c, 1)
        ranking = editor.Ranking(self.c, 1, items)
        ranking.feedback[preferred] = (2, ["positive"])
        cache = {"picked": [{"id": initial}, {"id": preferred}]}
        with patch.object(editor, "get_curation", return_value=cache):
            rows, rejected = editor.selection(self.c, 1, self.pref, items=items, ranking=ranking)
            self.assertEqual([x["id"] for x in rows], [preferred])
            self.assertEqual(rejected[initial], "超出条数")

    def test_only_journal_or_broad_interest_keeps_its_scope(self):
        match = self.add("SiC color centers", journal="Test Journal")
        outside = self.add("Other science", journal="Other Journal")
        self.topic.update(any=[], sources=["Test Journal"])
        self.check([match])
        self.topic.update(any=["SiC"], sources=[])
        self.check([match])
        self.topic.update(any=[])
        self.check([outside, match])

    def test_repeated_spellings_do_not_multiply_subscription_points(self):
        self.topic["any"] = ["自热", "Self-heating", "self heating", "TCAD"]
        specific = self.add("TCAD and self-heating in transistors")
        redundant = self.add("Self heating / self-heating 自热")
        self.check([specific, redundant])

    def test_weak_metadata_does_not_fill_a_vacant_slot(self):
        self.topic["any"] = ["SiC", "TCAD", "MOSFET", "Interface"]
        focused = self.add("SiC MOSFET hot carrier degradation")
        self.add("Noise in detectors", journal="TCAD", authors="Interface", summary="MOSFET")
        self.check([focused])

    def test_versions_share_one_slot_and_dismissal_is_respected(self):
        name = "Thermal boundary conductance in SiC junctions"
        journal = self.add(name, doi="10.1234/official")
        preprint = self.add("Thermal boundary conductance in SiC junctions.", preprint=True,
                            doi="10.1234/preprint")
        self.check([journal])
        s.mark_reading(self.c, 1, preprint, "dismiss")
        self.check([])
        s.mark_reading(self.c, 1, preprint, "restore")
        self.check([journal])
        self.assertEqual(len(s.visible(self.c, 1)), 2)

    def test_earlier_issue_and_duplicate_title_have_a_bounded_cooldown(self):
        self.topic["any"].append("TCAD")
        old = self.add("Thermal boundary conductance in SiC films", age=23)
        self.issue(old, 22)
        first = self.add("TCAD simulations of SiC MOSFETs", age=1)
        self.issue(first, 1)
        self.add("TCAD simulations of SiC MOSFETs.", preprint=True)
        other = self.add("TCAD simulations of SiC diodes")
        self.check([other, old])
        self.assertEqual(len(s.visible(self.c, 1)), 4)

    def test_distinct_formal_dois_and_similar_material_names_survive(self):
        ids = [self.add("Thermal boundary conductance in SiC films", doi="10.1234/" + x)
               for x in ("alpha", "beta")]
        self.check(ids[::-1])

    def test_cached_picks_do_not_repeat_yesterdays_paper(self):
        first = self.add("Thermal boundary conductance in SiC films")
        self.issue(first, 1)
        other = self.add("Thermal boundary conductance of contacts on SiC")
        self.pref["smart_curate"] = True
        picked = {"picked": [{"id": first}, {"id": other}]}
        with patch("labbrief.recommendations.editor.get_curation", return_value=picked):
            rows, _ = editor.selection(self.c, 1, self.pref)
        self.assertEqual([p["id"] for p in rows], [other])

    def test_arxiv_doi_and_version_links_survive_changed_titles_as_one_work(self):
        self.topic.update(preprints=True, any=["SiC"])
        old = self.add("SiC preprint", url="https://arxiv.org/abs/2501.00001v1", preprint=True)
        self.add("Revised analysis of SiC", doi="10.48550/arXiv.2501.00001", preprint=True, age=1)
        other = self.add("Other SiC study", url="https://arxiv.org/abs/2501.00002v1")
        self.issue(old, 1)
        self.check([other])
        self.add("Revised SiC study", url="https://arxiv.org/abs/2501.00002v2", age=2)
        self.check([other])

    def test_link_only_formal_dois_remain_distinct_and_arxiv_doi_is_a_preprint(self):
        name = "Thermal boundary conductance in crystalline SiC films"
        journal = self.add(name, doi="10.1234/official")
        other = self.add(name, url="https://doi.org/10.1234/different")
        self.add("Unrelated SiC manuscript", doi="10.48550/arxiv.2501.00002")
        self.topic["preprints"] = False
        self.check([other, journal])

    def test_personal_cooldown_applies_to_news_and_clues(self):
        self.topic.update(clues=True)
        self.c.execute("UPDATE switches SET enabled=1 WHERE code='ai'")
        self.pref["topics"]["ai"].update(enabled=True, any=[])
        old = s.put(self.c, dict(type="ai", title="Robotics news"), 0, "manual")
        clue = s.put(self.c, dict(topic="paper", type="clue", title="SiC news"), 0, "manual")
        other = s.put(self.c, dict(type="ai", title="Open source news"), 0, "manual")
        editions.record(self.c, 1, "daily", s.now() - dt.timedelta(days=1),
                        [s.require_doc(self.c, 1, doc) for doc in (old, clue)], "web")
        self.check([other])

    def test_mixed_sources_keep_relevance_when_the_pool_is_small(self):
        target = self.add("SiC thermal boundary conductance")
        self.add("SiC color centers", preprint=True)
        generic = self.add("SiC contacts")
        items = s.visible(self.c, 1)
        items[generic]["source"] = "联网检索"
        rows, _ = editor.candidate_pool(self.c, 1, self.pref, items=items, max_paper=1)
        self.assertEqual([row["id"] for row in rows], [target])

    def test_curation_keeps_a_new_paper_with_the_same_acronym_but_not_an_old_reference(self):
        self.topic["any"] = ["SiC"]
        self.pref["smart_curate"] = True
        s.save_rules(self.c, 1, self.pref)
        old = self.add("TCAD simulations of SiC diodes")
        other = self.add("TCAD simulations of SiC MOSFETs")
        self.add("SiC manuscript with changed title", doi="10.1234/repeat")
        memory = [{"theme": "TCAD simulations of SiC diodes", "ref": "10.1234/repeat", "doc": old,
                   "date": (s.now().date() - dt.timedelta(days=1)).isoformat(), "gist": ""}]
        self.issue(old, 1)
        self.c.commit()
        with (patch("labbrief.llm.load_config", return_value={"model": "mock"}),
              patch("labbrief.llm.configured", return_value=True), patch("labbrief.feeds.websearch.configured", return_value=False),
              patch("labbrief.recommendations.editor.recent_memory", return_value=memory),
              patch("labbrief.recommendations.editor.model", return_value=s.pack({"picked": [{"id": other}]})) as model):
            editor.curate_user(1, force=True)
        model.assert_called_once()
        self.assertEqual([r["id"] for r in model.call_args.args[1]["candidates"]], [other])
