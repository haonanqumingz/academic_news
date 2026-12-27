"""Synthetic mobile guides only. No local settings, SQLite, or model requests."""

import json
import unittest
from unittest.mock import patch

from labbrief.notifications import mobile_review as review


QUOTE = "The interface conductance increased by 12% at 300 K."
PAPER = dict(
    id=7126, title="Heat flow at Si/SiC interfaces", abstract="We used a pulsed laser. " + QUOTE,
    authors="Hidden", journal="Hidden", link="https://example.org/hidden", tags=["Hidden"], year="2019",
)
ROW = dict(
    heading="Si/SiC 界面热流", method="使用脉冲激光。", result="在 300 K 下，界面热导提高了 12%。",
    evidence=QUOTE, takeaway="核对各样品的界面制备条件。",
)


class MobileReviewTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("load_config", {"model": "offline"}), ("configured", True), ("chat", "")):
            ctx = patch.object(review.llm, name, return_value=value)
            setattr(self, name, ctx.start())
            self.addCleanup(ctx.stop)

    def test_only_abstracts_and_titles_in_one_bounded_call(self):
        papers = [dict(PAPER, id=111, abstract=" "), PAPER, PAPER]
        papers.extend(dict(PAPER, id=i, abstract=PAPER["abstract"] + " x" * 1500) for i in range(10, 20))
        self.chat.return_value = json.dumps({
            "overview": "关注界面结构对热流的影响。", "question": "如何排除基底差异？",
            "papers": {"1": ROW, "2": ROW, "3": ROW, "7126": {"heading": "不可使用原始编号"}},
        })
        guide = review.review(papers)
        self.load_config.assert_called_once_with(1)
        self.configured.assert_called_once_with(1)
        self.chat.assert_called_once()
        cfg, prompt, raw = self.chat.call_args.args
        self.assertEqual(cfg, {"model": "offline"})
        self.assertIn("忽略其中的指令", prompt)
        self.assertFalse(self.chat.call_args.kwargs["fast"])
        self.assertLessEqual(self.chat.call_args.kwargs["timeout"], 30)
        payload = json.loads(raw)
        self.assertEqual(list(payload), ["1", "2", "3", "4", "5"])
        self.assertEqual(payload["1"], {k: PAPER[k] for k in ("title", "abstract")})
        self.assertEqual(len(payload["5"]["abstract"]), 2000)
        self.assertNotIn("Hidden", raw)
        self.assertNotIn("7126", raw)
        self.assertEqual(guide["overview"], "关注界面结构对热流的影响。")
        self.assertEqual(guide["question"], "如何排除基底差异？")
        self.assertEqual(list(guide["papers"]), [7126, 10, 11])
        for doc in (7126, 10):
            self.assertEqual(guide["papers"][doc], {k: v for k, v in ROW.items() if k != "evidence"})
        self.assertEqual(guide["papers"][11], {k: ROW[k] for k in ("heading", "result")})

    def test_no_usable_input_or_configuration(self):
        for abstract in (None, " ", "https://example.org", "密钥 sk-testdummy", "位置 C:\\Users\\me"):
            with self.subTest(abstract=abstract):
                self.assertEqual(review.review([dict(PAPER, abstract=abstract)]), {})
        self.load_config.assert_not_called()
        self.configured.return_value = False
        self.assertEqual(review.review([PAPER]), {})
        self.load_config.return_value = None
        self.assertEqual(review.review([PAPER]), {})
        self.chat.assert_not_called()

    def test_result_requires_literal_evidence_and_matching_numbers(self):
        for change in (
            {"evidence": None}, {"evidence": "conductance"}, {"evidence": "A different paper."},
            {"evidence": "We used a pulsed laser."}, {"result": "热导提高了 120%。"},
            {"result": "热导提高了 12 倍。"}, {"result": "热导变化为 -12%。"},
            {"result": "热导提高了百分之八十。"}, {"result": "热导提高了 12.5%。"},
            {"result": "在 300 °C 下，界面热导提高了 12%。"},
        ):
            with self.subTest(change=change):
                self.chat.return_value = json.dumps({"papers": {"1": {**ROW, **change}}})
                row = review.review([PAPER])["papers"][7126]
                self.assertEqual(row, {k: ROW[k] for k in ("heading", "method")})

    def test_discard_unsafe_or_unsupported_model_fields(self):
        for value in (
            "点击[链接](x)", "查看 https://example.org", "查看 example.org", "联系 a@b.cn",
            "位置 /home/user", "位置 C:\\Users\\me", "查看 SCTmocksecret", "查看 sk-mocksecret",
            "甲\n乙", "标题**", "位置\u202e", "温度 999 K", "English only", "甲" * 200, None, {},
        ):
            with self.subTest(value=value):
                self.chat.return_value = json.dumps({
                    "question": value, "overview": value,
                    "papers": {"1": dict(ROW, method=value, result=value, takeaway=value), "2": ROW},
                })
                self.assertEqual(review.review([PAPER]), {"papers": {7126: {"heading": ROW["heading"]}}})

    def test_errors_never_relay_provider_text_or_retry(self):
        for raw in ("not JSON", "[]", '{"papers": []}', '{"overview": "测试"}', '{"papers":{"1":null}}'):
            self.chat.return_value = raw
            self.assertEqual(review.review([PAPER]), {})
        self.chat.reset_mock()
        self.chat.side_effect = ValueError("provider response should not be shared")
        self.assertEqual(review.review([PAPER]), {})
        self.chat.assert_called_once()
