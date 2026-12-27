"""Chinese digest validation on public-style fixtures only. No I/O or model calls."""

import json
import unittest
from unittest.mock import patch

from labbrief.notifications import mobile_review
from labbrief.notifications.review_validation import _field, _UNSAFE, validate


QUOTE = "This bridge improved conductance by 12% at 300 K."
PAPER = dict(title="SiC phonon bridge", abstract=f"At 420 K we tested 3 nm films. {QUOTE}")
ROW = dict(
    heading="SiC 声子桥",
    abstract_zh="在 420 K 下测量 3 nm 薄膜。该声子桥在 300 K 下使热导提高了 12%。",
    method="比较薄膜热输运。",
    innovation="声子桥在 300 K 下使热导提高了 12%。",
    relevance="可与 Si/a-SiO₂/4H-SiC 的 NEP 模拟对照，核对 TCAD 中的热边界条件。",
    evidence=QUOTE,
)


class ReviewValidation(unittest.TestCase):
    def test_only_expected_fields_and_plain_chinese(self):
        expected = {k: v for k, v in ROW.items() if k != "evidence"}
        row = dict(ROW, private="never shown", abstract_zh=ROW["abstract_zh"].replace("。该", "。\r\n该"))
        expected["abstract_zh"] = expected["abstract_zh"].replace("。该", "。 该")
        self.assertEqual(validate(row, PAPER), expected)
        self.assertFalse(_field("换行\n标题", 30))
        for bad in [None, [], {}, 42, "English only", "文" * 1801]:
            with self.subTest(bad=type(bad)):
                self.assertNotIn("abstract_zh", validate(dict(ROW, abstract_zh=bad), PAPER))

    def test_no_claims_from_title_only_or_invalid_paper(self):
        for ab in ["", " ", None, 12, "visit https://example.org"]:
            self.assertEqual(validate(ROW, dict(PAPER, abstract=ab)), {"heading": ROW["heading"]})
        self.assertEqual(validate([], PAPER), {})
        self.assertEqual(validate(ROW, {}), {})
        self.assertEqual(validate(dict(ROW, heading="错误标题 420 K"), PAPER), {})

    def test_innovation_requires_a_local_quote_that_matches_the_numbers(self):
        for quote in [None, [], "bridge", "Other paper at 300 K.", "At 420 K we tested 3 nm films."]:
            item = validate(dict(ROW, evidence=quote), PAPER)
            self.assertNotIn("innovation", item)
            self.assertEqual(item["abstract_zh"], ROW["abstract_zh"])
        self.assertIn("innovation", validate(dict(ROW, evidence=QUOTE.replace(" by ", "\nby ")), PAPER))
        self.assertNotIn("innovation", validate(dict(ROW, innovation="在 420 K 下提高 12%。"), PAPER))

    def test_software_name_from_title_does_not_authorize_unrelated_numbers(self):
        paper = dict(PAPER, title="phono3py-gpu: phonon transport")
        row = dict(ROW, innovation="为phono3py改进调度方法。")
        self.assertEqual(validate(row, paper)["innovation"], row["innovation"])
        for value in ("改进phono4py方法。", "为phono3py提速 3 倍。", "在 3 K 下使用phono3py。"):
            self.assertNotIn("innovation", validate(dict(row, innovation=value), paper))

    def test_no_links_credentials_formatting_or_invisible_characters(self):
        for unsafe in (
            "查看 https://example.org", "见 example.cn", "联系 a@b.org", "请看 /home/user",
            r"位置 D:\papers", "泄露 SCTOfflineFakeSecret", "查看 sk-mocksecret",
            "访问 127.0.0.1", "导读\u202e", "说明**", "点击[链接](x)", "全角＃标题",
            r"调用 \input{folder}", "令牌 bearer demo", "详见 <script>",
        ):
            with self.subTest(unsafe=unsafe):
                item = validate(dict(ROW, relevance=unsafe), PAPER)
                self.assertNotIn("relevance", item)
                self.assertEqual(item["innovation"], ROW["innovation"])

    def test_accept_units_ranges_and_formulae_in_common_source_notations(self):
        samples = [
            ("The gap is between 60 and 80 meV.", "能隙在 60 至 80 meV 之间。"),
            ("3C-SiC changed from 4.02 to 3.30 m2 K GW−1 at 300 K.",
             "300 K 时，3C-SiC 从 4.02 m²·K/GW 降至 3.30 m²·K/GW。"),
            (r"$\texttt{phono3py-gpu}$: 12$\times$ over a 64-core CPU. Pb(Zr$_{1-x}$Ti$_x$)O$_3$, $x \le 0.75$.",
             "phono3py-gpu 比 64 核 CPU 快 12 倍。对 Pb(Zr₁₋ₓTiₓ)O₃，x≤0.75。"),
            (r"Al(111)/AlN(0001), 11-21 THz; 99.3 MW m$^{-2}$ K$^{-1}$ (34.5%).",
             "在 Al(111)/AlN(0001) 中为 11–21 THz，降低 99.3 MW/(m²·K)（34.5%）。"),
            (r"At 1000 $^\circ$C, 13.8 to 24.6 W m$^{-1}$ K$^{-1}$; nearly sevenfold.",
             "在 1000 ℃ 下，从 13.8 增至 24.6 W/(m·K)，接近七倍。"),
            ("After annealing at 500 °C, 10.5 MPa. Near 16 THz: 50%.",
             "经过 500 ℃ 退火，强度 10.5 MPa。16 THz 附近占 50%。"),
        ]
        for source, translation in samples:
            with self.subTest(translation=translation):
                self.assertIsNone(_UNSAFE.search(source))
                item = validate(dict(ROW, abstract_zh=translation), dict(PAPER, abstract=source))
                self.assertEqual(item["abstract_zh"], translation)

    def test_reject_new_or_changed_units_signs_percentages_and_factors(self):
        for value in ("提高 120%", "提高 12 倍", "提高百分之十二", "提高 12", "降低 −12%",
                      "温度 300 ℃", "厚度 3 mm", "功率 300 W", "提升七倍", "厚度为 300 nm"):
            with self.subTest(value=value):
                for key in ("abstract_zh", "method", "innovation", "relevance"):
                    self.assertNotIn(key, validate(dict(ROW, **{key: value}), PAPER))
        self.assertFalse(_field("热导 3 MW/(m²·K)", 60, "3 MW/(m·K)"))
        self.assertFalse(_field("热频率 16 GHz", 60, "16 THz"))

    def test_measurements_may_move_but_not_be_omitted_or_reversed(self):
        original = "Thermal resistance decreased from 4.02 to 3.30 m2 K GW−1 at 300 K."
        paper = dict(PAPER, abstract=original)
        good = "300 K 时，热阻从 4.02 降至 3.30 m²·K/GW。"
        self.assertEqual(validate(dict(ROW, abstract_zh=good), paper)["abstract_zh"], good)
        for bad in ("热阻发生了变化。", "热阻由 4.02 降至 3.30 m²·K/GW。", "300 K 下热阻降至 3.30 m²·K/GW。",
                    "在 300 K 下，热阻从 3.30 升至 4.02 m²·K/GW。",
                    "在 300 K 下，热阻从 3.30 降至 4.02 m²·K/GW。",
                    good.replace("降至", "升至"), good.replace("300 K", "300 摄氏度")):
            with self.subTest(translation=bad):
                row = validate(dict(ROW, abstract_zh=bad), paper)
                self.assertNotIn("abstract_zh", row)
                self.assertEqual(row["heading"], ROW["heading"])
        self.assertFalse(_field("温度 300 摄氏度", 40, "at 300 K"))

    def test_conductance_is_not_interchangeable_with_conductivity_or_resistance(self):
        paper = dict(title="Thermal boundary conductance", abstract="We measured the thermal boundary conductance.")
        row = dict(heading="界面热导", abstract_zh="我们测量了界面热导。")
        self.assertEqual(validate(row, paper), row)
        for incorrect in ("界面热阻", "热导率", "导热系数"):
            with self.subTest(term=incorrect):
                self.assertFalse(validate(dict(row, heading=incorrect), paper))
                self.assertNotIn("abstract_zh", validate(dict(row, abstract_zh=f"我们测量了{incorrect}。"), paper))

    def test_unsupported_novelty_quantities_and_opposite_direction(self):
        preparation = "The Si film was annealed."
        paper = dict(PAPER, abstract=f"{preparation} Conductivity decreased.")
        for claim in ("首次证明氧化层显著提高界面热导。", "退火提高界面热导。", "首创薄膜退火方法。"):
            self.assertNotIn("innovation", validate(dict(ROW, evidence=preparation, innovation=claim), paper))
        self.assertNotIn("innovation", validate(dict(ROW, innovation="声子桥使热导降低 12%。"), PAPER))
        self.assertNotIn("innovation", validate(dict(ROW, innovation="声子桥提高了热导率。"), PAPER))

    def test_no_inferred_acceleration_across_transport_solvers(self):
        source = "A GPU plugin that accelerates Boltzmann and Wigner thermal transport."
        paper = dict(title="phono3py-gpu for transport", abstract=source)
        for bad in ("按需查阅，可用于加速声子输运与频谱热导计算。", "建议精读，直接用于 NEMD 提速。",
                    "可加速 GPUMD 的运行。"):
            for key in ("relevance", "method", "innovation"):
                with self.subTest(claim=bad, field=key):
                    result = validate(dict(ROW, evidence=source, **{key: bad}), paper)
                    self.assertNotIn(key, result)
                    self.assertIn("heading", result)
        caveat = "建议精读，关注 Wigner 求解。不能据此推断 GPUMD 可加速。"
        self.assertEqual(validate(dict(ROW, relevance=caveat), paper)["relevance"], caveat)

    def test_common_tex_is_valid_model_input_and_output_stays_plain(self):
        for original, translation in [
            (r"$\kappa$ decreases by 9\% at $271\,\mathrm{K}$.", "在 271 K 下热导率降低 9%。"),
            (r"A 5-nm-thick film.", "薄膜厚 5 nm。"),
            (r"See $\langle\bar{x}\rangle$, $\sqrt{T}$ and $\mathcal{H}$.", "考察能量与温度的关系。"),
        ]:
            with self.subTest(source=original):
                self.assertIsNone(_UNSAFE.search(original))
                result = validate(dict(ROW, abstract_zh=translation), dict(PAPER, abstract=original))
                self.assertEqual(result["abstract_zh"], translation)
        for unsafe in (r"\input{file}", r"\include{file}", r"\kappafolder\private", r"\\server\dir"):
            self.assertIsNotNone(_UNSAFE.search(unsafe))
        self.assertFalse(_field(r"热导率为 $\kappa$", 30))

    def test_real_source_clipping_decides_excerpt_label_and_batch_is_bounded(self):
        text = r"$\kappa$ decreases by 9\%."
        papers = [dict(PAPER, id=i, abstract=text + (" A." * 3000 if i == 1 else "")) for i in range(8)]
        # The model must not be able to hide clipping or invent a clipping flag.
        raw = {"papers": {str(i + 1): {"heading": "热输运", "abstract_zh": "热导率降低 9%。",
                                       "abstract_excerpt": i != 1} for i in range(8)}}
        for deepseek, limit in [(True, 8000), (False, 2000)]:
            with (patch.object(mobile_review, "_research_focus", return_value=""),
                  patch.object(mobile_review.llm, "load_config", return_value={"model": "test"}),
                  patch.object(mobile_review.llm, "configured", return_value=True),
                  patch.object(mobile_review.llm, "chat", return_value=json.dumps(raw)) as api,
                  patch.object(mobile_review, "_deepseek", return_value=json.dumps(raw)) as account):
                notes = mobile_review.review(papers, deepseek=deepseek)["papers"]
                model = account if deepseek else api
                model.assert_called_once()
                (api if deepseek else account).assert_not_called()
                payload = json.loads(model.call_args.args[-1])
                self.assertEqual(len(payload), 5)
                self.assertLessEqual(len(payload["2"]["abstract"]), limit)
                self.assertEqual(list(notes), list(range(5)))
                self.assertEqual([i for i in notes if notes[i].get("abstract_excerpt")], [1])
