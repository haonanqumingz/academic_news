"""Offline project assignment and explanation checks using synthetic metadata."""

import unittest
from copy import deepcopy

from labbrief import store as s
from labbrief.recommendations import semantic


def paper(title, action=None, stars=0, **fields):
    marks = {action: "2026-01-01"} if action else {}
    if stars:
        marks.update(read="2026-01-01", rated="2026-01-02")
    return dict(topic="paper", type="paper", title=title, activity=marks, rating=stars) | fields


class Semantic(unittest.TestCase):
    def test_concept_keys_count_aliases_once_and_keep_physical_quantities_separate(self):
        keys = {semantic.term_key(word) for word in ("TBC", "界面热导", "thermal boundary conductance")}
        self.assertEqual(keys, {"界面热导"})
        self.assertEqual(semantic.term_key("SiC"), semantic.term_key("碳化硅"))
        self.assertEqual(semantic.term_key("Self-Heating"), semantic.term_key("自热"))
        self.assertEqual(semantic.term_key("reactive-ion etching"), "reactive ion etching")
        terms = ["界面热导", "界面热阻", "thermal conductivity"]
        self.assertEqual(semantic.match_terms(paper("测量界面热导率"), terms), ["thermal conductivity"])
        self.assertFalse(semantic.match_terms(paper("热边界电阻和边界电导"), terms))
        self.assertFalse(semantic.match_terms(paper("Interfacial thermal conductivity"), ["TBC", "TBR"]))

    def test_project_terms_keep_original_spelling_and_distinguish_related_concepts(self):
        obj = paper("Thermal boundary conductance in silicon carbide", tags=["TCAD"],
                    evidence="论文摘要", excerpt="Measured phonon transmission at a junction")
        terms = ["界面热导", "界面热阻", "TBC", "热导率", "声子透射", "SiC", "TCAD", "传热", "SIC", "Si"]
        self.assertEqual(semantic.match_terms(obj, terms), ["界面热导", "TBC", "声子透射", "SiC", "TCAD", "SIC"])
        self.assertEqual(semantic.match_terms(paper("Kapitza resistance"), terms), ["界面热阻"])
        self.assertEqual(semantic.match_terms(paper("NEP for silicon"), ["MLIP", "神经演化势"]), ["神经演化势"])

    def test_untrusted_snippets_and_automatic_summaries_do_not_assign_projects(self):
        for evidence in ("联网检索", "仅题录", "订阅描述"):
            obj = paper("Growth", excerpt="TCAD", evidence=evidence, summary="self-heating", authors="NEP")
            self.assertFalse(semantic.match_terms(obj, ["TCAD", "自热", "神经演化势"]))
        obj = paper("Growth", excerpt="TCAD", evidence="导入摘录")
        self.assertEqual(semantic.match_terms(obj, ["tcad"]), ["tcad"])
        self.assertEqual(semantic.match_terms(paper("TCAD", wx=True), ["TCAD"]), [])

    def test_automatic_tags_cannot_reintroduce_ambiguous_concepts(self):
        power = s.clean(dict(type="paper", title="Noise-equivalent power (NEP) in a sensor"))
        snippet = s.clean(dict(type="paper", title="Optical sensors", excerpt="machine learning potential",
                               evidence="联网检索", tags=["Detector"]))
        self.assertEqual(semantic.match_terms(power, ["NEP", "MLIP"]), [])
        self.assertEqual(semantic.match_terms(snippet, ["MLIP", "Detector"]), ["Detector"])

    def test_acronym_boundaries_and_mixed_scripts(self):
        obj = paper("新型ＳｉＣ器件 Self‑Heating in Si-on-SiC")
        self.assertEqual(semantic.match_terms(obj, ["自热", "Si on SiC", "碳化硅"]), ["自热", "Si on SiC", "碳化硅"])
        for title in ["Neptune basics", "Thermal barrier coatings (TBC)", "Noise-equivalent power (NEP)"]:
            self.assertFalse(semantic.match_terms(paper(title), ["界面热导", "神经演化势", "SiC"]))
        self.assertEqual(semantic.match_terms(paper("C++ models"), ["C++", "("]), ["C++"])

    def test_equivalence_relationship_and_polarity(self):
        items = {1: paper("Thermal boundary conductance in quartz", stars=5),
                 2: paper("Kapitza resistance in silicon"), 3: paper("界面热导"),
                 4: paper("Phonon transmission in a junction"), 5: paper("Thermal conductivity in bulk SiC"),
                 6: paper("Thermal boundary conductance in diamond"), 7: paper("Kapitza resistance", wx=True)}
        before = deepcopy(items)
        result = semantic.signals(items)
        self.assertEqual(items, before)
        self.assertEqual(result.keys(), {2, 3, 4})
        self.assertEqual(result[2], (0.8, ["5 星 · 界面热导 → 界面热阻"]))
        self.assertGreater(result[3][0], result[2][0])
        items[1]["activity"]["dismiss"] = "2026-01-03"
        self.assertLess(semantic.signals(items)[2][0], 0)
        items[1] = paper("Thermal boundary conductance in quartz", stars=3)
        self.assertFalse(semantic.signals(items))

    def test_paper_votes_once_and_never_for_itself(self):
        items = {1: paper("NEP and electrothermal models", stars=5),
                 2: paper("MLIP for self heating")}
        self.assertEqual(semantic.signals(items)[2][0], 0.8)
        items[3] = paper("Neuroevolution potentials", stars=1)
        self.assertEqual(semantic.signals(items)[2][0], 0)
        items[1] = paper("MLIP and NEP", "want")
        self.assertNotIn(1, semantic.signals({1: items[1]}))
        self.assertFalse(semantic.signals({1: items[1], 2: paper("NEP and MLIP")}))
        self.assertFalse(semantic.signals({1: paper("SiC", "read"), 2: paper("碳化硅")}))

    def test_positive_and_negative_limits_with_technical_abstracts(self):
        for rating, expected in ((1, -1.5), (5, 1.5)):
            items = {i: paper(f"材料 {i}", stars=rating, evidence="论文摘要", excerpt="Density functional theory")
                     for i in range(7)}
            items[7] = paper("DFT for oxide growth")
            self.assertEqual(semantic.signals(items)[7][0], expected)
            items[7]["topic"] = "ai"
            self.assertNotIn(7, semantic.signals(items))

    def test_cooccurrence_requires_distinct_support_and_is_positive_only(self):
        items = {1: paper("Plasmonic resonance", "want"), 2: paper("Metasurface response")}
        for i in range(3, 8):
            items[i] = paper("Plasmonic metasurface A")
        self.assertFalse(semantic.signals(items))
        items[6] = paper("Plasmonic metasurface B")
        items[7] = paper("Plasmonic metasurface C")
        result = semantic.signals(items)
        self.assertIn("3 篇题名中共现", result[2][1][0])
        self.assertGreater(result[2][0], 0)
        items[1] = paper("Plasmonic resonance", "dismiss")
        self.assertFalse(semantic.signals(items))
        items[1] = paper("Plasmonic resonance", "want")
        items[8] = paper("Plasmonic gold")
        items[9] = paper("Plasmonic helium")
        self.assertFalse(semantic.signals(items))


if __name__ == "__main__":
    unittest.main()
