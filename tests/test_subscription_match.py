"""Personal subscription filters against synthetic paper metadata, without a database."""

import unittest
from unittest.mock import patch

from labbrief import store as s
from labbrief.recommendations import editor


class SubscriptionMatch(unittest.TestCase):
    def match(self, title, *terms, must=(), exclude=(), personal=True, kind="paper", **fields):
        item = s.clean(dict(title=title, type=kind, **fields)) | {"sources": []}
        pref = s.default_rules()
        pref["topics"][kind].update(any=list(terms), must=list(must), exclude=list(exclude))
        with patch.object(s, "PERSONAL", personal):
            return editor.match(item, pref, {kind: True})

    def test_equivalents_use_the_original_subscription_label_and_strongest_field_once(self):
        title = "Thermal boundary conductance in films"
        self.assertEqual(self.match(title, "界面热导"), (True, "界面热导", 2))
        self.assertEqual(self.match("界面热导的测量", "TBC"), (True, "TBC", 2))
        self.assertEqual(self.match(title, "界面热导", "TBC", "interfacial thermal conductance",
                                    must=["TBC"], excerpt="TBC and 界面热导"), (True, "界面热导", 2))
        self.assertEqual(self.match("Films", "界面热导", excerpt=title, evidence="论文摘要"),
                         (True, "界面热导", 1))
        self.assertEqual(self.match("Films", "界面热导", tags=["Kapitza conductance"]),
                         (True, "界面热导", 1))

    def test_physical_quantities_and_related_topics_do_not_cross_match(self):
        for title in ("测量界面热导率", "热边界热导率", "Interfacial thermal conductivity",
                      "Thermal boundary resistance", "Phonon transmission", "Thermal barrier coatings (TBC)"):
            with self.subTest(title=title):
                self.assertFalse(self.match(title, "界面热导", "TBC")[0])
        self.assertTrue(self.match("测量界面热导率", "thermal conductivity")[0])
        self.assertFalse(self.match("SiC electrothermal simulation", "自热")[0])
        self.assertFalse(self.match("Phonon scattering", "声子输运")[0])
        self.assertFalse(self.match("声子传输系数的测量", "声子输运")[0])

    def test_acronym_boundaries_and_automatic_tags(self):
        for title, term in [("Neptune", "NEP"), ("Sicily", "SiC"), ("soil mechanics", "SOI"),
                            ("cmd.exe", "MD"), ("SiO₂", "Si"), ("TBC2", "界面热导"),
                            ("Noise-equivalent power (NEP)", "机器学习势"),
                            ("Noise-equivalent power (NEP)", "NEP")]:
            with self.subTest(title=title, term=term):
                self.assertFalse(self.match(title, term)[0])
        self.assertFalse(self.match("TBC in turbines", "界面热导",
                                    excerpt="The thermal barrier coating was annealed.")[0])
        self.assertFalse(self.match("Thermal boundary", "界面热导", excerpt="conductance")[0])

    def test_materials_and_device_terms(self):
        for title, term in [("4H-SiC器件", "碳化硅"), ("新型ＳｉＣ器件", "SiC"),
                            ("SiO₂ films", "二氧化硅"), ("Silicon-on-silicon carbide", "Si-on-SiC"),
                            ("Silicon carbide interfaces", "SiC 界面"), ("碳化硅界面", "SiC interface"),
                            ("Self‑heating in transistors", "器件自热"), ("SOI MOSFETs", "SOI MOSFET"),
                            ("Electro-thermal analysis", "电热耦合"), ("Phonon transport", "声子输运")]:
            with self.subTest(title=title, term=term):
                self.assertEqual(self.match(title, term), (True, term, 2))

    def test_default_stem_and_literal_feed_categories_still_match(self):
        for title, term in [("DFT study", "第一性原理"), ("AIMD simulations", "分子动力学"),
                            ("NEP for silicon", "机器学习势"), ("Thermal conductivity", "thermal conduct"),
                            ("Thermal conductance", "thermal conduct"), ("Oxide interfaces", "interface")]:
            with self.subTest(title=title, term=term):
                self.assertTrue(self.match(title, term)[0])
        self.assertFalse(self.match("Thermal conductor", "thermal conduct")[0])
        self.assertFalse(self.match("NEP for silicon", "MLIP")[0])

    def test_literal_constraints_precede_any_term_expansion(self):
        title = "SiC thermal boundary conductance"
        self.assertEqual(self.match(title, "界面热导", must=["SiC", "TCAD"]), (False, "缺少 · TCAD", 0))
        self.assertEqual(self.match(title, "界面热导", exclude=["SiC"]), (False, "已排除 · SiC", 0))
        self.assertEqual(self.match(title, "界面热导", must=["TBC"]), (False, "缺少 · TBC", 0))
        self.assertEqual(self.match(title, "界面热导", must=["SiC"], exclude=["TBC"]),
                         (True, "界面热导、SiC", 4))
        self.assertFalse(self.match(title, "TCAD", must=["SiC"])[0])
        self.assertEqual(self.match(title), (True, "订阅整个板块", 0))

    def test_no_expansion_from_weak_fields_or_snippets(self):
        for name in ("summary", "authors", "journal"):
            with self.subTest(field=name):
                self.assertFalse(self.match("Films", "界面热导", **{name: "TBC"})[0])
                self.assertFalse(self.match("Films", "TBC", **{name: "TBC"})[0])
        self.assertEqual(self.match("Films", must=["TBC"], journal="TBC"), (True, "TBC", 0))
        snippet = dict(evidence="联网检索", excerpt="Thermal boundary conductance")
        self.assertFalse(self.match("Films", "界面热导", **snippet)[0])
        self.assertEqual(self.match("Films", "thermal boundary conductance", **snippet),
                         (True, "thermal boundary conductance", 1))
        self.assertFalse(self.match("Films", "机器学习势", evidence="联网检索",
                                    excerpt="Machine learning potential")[0])
        self.assertFalse(self.match("Thermal barrier coating", "TBC", evidence="联网检索",
                                    excerpt="An overview of TBC")[0])
        self.assertTrue(self.match("DFT study", "第一性原理", **snippet)[0])

    def test_team_and_news_keep_literal_filters(self):
        title = "Thermal boundary conductance"
        self.assertFalse(self.match(title, "界面热导", personal=False)[0])
        self.assertFalse(self.match(title, "界面热导", kind="ai")[0])
        self.assertEqual(self.match("Self heating 自热", "self heating", "自热", personal=False),
                         (True, "self heating、自热", 4))
