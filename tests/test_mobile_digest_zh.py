"""Chinese WeChat presentation using only synthetic public metadata and translations."""
import unittest
from unittest.mock import patch

from labbrief.notifications import mobile_digest as digest


class ChineseDigest(unittest.TestCase):
    def setUp(self):
        self.day = "2026-01-01"
        self.papers = [
            dict(id=n, title=f"Transport across interface {n}", journal="Letters", year="2026",
                 authors="A. Author; B. Author", abstract=f"We show a change of {n}% at 300 K.",
                 tags=[], link=f"https://doi.org/10.1234/test{n}")
            for n in range(1, 6)
        ]
        self.papers[1].update(journal="arXiv:2601.12345", link="https://arxiv.org/abs/2601.12345")
        self.notes = {
            n: dict(heading=f"界面输运研究{n}", method=f"比较样品{n}。",
                    abstract_zh=f"在 300 K 下变化了 {n}%。", innovation=f"改进方法{n}。",
                    relevance=f"可参考对照组{n}。")
            for n in range(1, 6)
        }

    def render(self, mode="review"):
        return digest.render(self.day, self.papers, mode, {"papers": self.notes})

    def test_all_five_include_relevance_and_separate_translation_from_analysis(self):
        self.papers.reverse()
        title, body = self.render()
        self.assertIn("5 篇", title)
        self.assertIn("预印本", body)
        self.assertIn("A. Author 等 · 2026 · Letters", body)
        self.assertIn("未核对全文", body)
        self.assertIn("AI", body)
        for label in ("主要研究", "摘要译文", "创新点", "参考价值"):
            self.assertEqual(body.count(label), 5)
        sections = body.split("### ")[1:]
        self.assertEqual(len(sections), 5)
        for i, (section, paper) in enumerate(zip(sections, self.papers), 1):
            self.assertTrue(section.startswith(f"{i:02}"))
            self.assertEqual(section.count(paper["link"]), 1)
            self.assertNotIn(paper["title"], section)
            self.assertNotIn(paper["abstract"], section)
            values = self.notes[paper["id"]]
            positions = [section.index(values[k]) for k in
                         ("heading", "method", "innovation", "relevance", "abstract_zh")]
            self.assertEqual(positions, sorted(positions))

    def test_source_excerpt_is_distinguished_from_a_full_translation(self):
        self.notes[2]["abstract_excerpt"] = True
        body = self.render()[1]
        self.assertEqual(body.count("摘要译文节选"), 1)
        self.assertEqual(body.count("原摘要已截取"), 1)
        self.assertEqual(body.count("摘要译文 · AI"), 4)

    def test_priorities_follow_personal_advice_instead_of_fixed_position(self):
        self.notes[2]["relevance"] = "按需查阅，参考实现。"
        self.notes[5]["relevance"] = "建议精读，核对界面条件。"
        body = self.render()[1]
        self.assertIn("AI 建议精读 05", body)
        self.assertNotIn("重点读", body)
        self.assertNotIn("## 快速看", body)

    def test_independent_fallbacks_and_no_inferences_from_metadata(self):
        del self.notes[1]
        self.papers[1]["abstract"] = ""
        self.notes[3].pop("abstract_zh")
        self.notes[4].pop("heading")
        sections = self.render()[1].split("### ")[1:]
        self.assertIn("本地导读", sections[0])
        self.assertIn(self.papers[0]["abstract"], sections[0])
        self.assertIn("仅题录", sections[1])
        self.assertIn(self.notes[2]["heading"], sections[1])
        for k in ("method", "abstract_zh", "innovation", "relevance"):
            self.assertNotIn(self.notes[2][k], sections[1])
        self.assertIn("摘要节选", sections[2])
        self.assertIn("暂无译文", sections[2])
        self.assertIn(self.notes[3]["innovation"], sections[2])
        self.assertIn(self.papers[3]["title"], sections[3])
        self.assertIn(self.notes[4]["abstract_zh"], sections[3])
        self.assertIn(self.notes[5]["relevance"], sections[4])

    def test_other_modes_ignore_model_text(self):
        for mode in ("links", "digest"):
            self.assertEqual(self.render(mode), digest.render(self.day, self.papers, mode))

    def test_full_translation_and_original_links_are_not_modified_by_markdown(self):
        self.notes[2]["heading"] = "层厚[2]与热输运"
        text = "观察不同厚度的界面。" * 12 + "热阻从 4.02 降至 3.30 m²·K/GW。"
        self.notes[2]["abstract_zh"] = text
        body = self.render()[1]
        self.assertIn(r"[层厚\[2\]与热输运](https://arxiv.org/abs/2601.12345)", body)
        self.assertIn(text, body.replace("\n", ""))
        self.assertNotIn("译文节选", body)

    def test_preserve_complete_references_under_utf8_pressure(self):
        for note in self.notes.values():
            note["abstract_zh"] *= 300
        title, body = self.render()
        self.assertIn("5 篇", title)
        self.assertLessEqual(len(body.encode()), digest.MAX_BYTES)
        self.assertIn("节选", body)
        self.assertEqual(body.count("参考价值"), 5)
        with patch.object(digest, "MAX_BYTES", 500):
            short_title, short = self.render()
        self.assertIn("5 篇", short_title)
        self.assertLessEqual(len(short.encode()), 500)
        for paper in self.papers:
            for text in (body, short):
                self.assertEqual(text.count(f"]({paper['link']})"), 1)
