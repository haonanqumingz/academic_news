import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from labbrief import editions, store as s
from labbrief.feeds import sources
from labbrief.recommendations import editor

ARXIV_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>http://arxiv.org/abs/2612.26150v1</id>
    <published>2026-12-17T12:00:00Z</published>
    <title>Light-Cone Monte Carlo for Equivariant MLIPs</title>
    <summary>We accelerate Metropolis inference for message-passing interatomic potentials by 8.8x with exact energy equivalence.</summary>
    <author><name>Alice Smith</name></author>
    <author><name>Bob Chen</name></author>
  </entry>
</feed>
"""

OPENALEX_JSON = json.dumps(
    {
        "results": [
            {
                "title": "Fine-tuning MLIP foundation models: a systematic study",
                "doi": "https://doi.org/10.1038/s41524-026-00001-x",
                "publication_date": "2026-12-17",
                "primary_location": {"source": {"display_name": "npj Computational Materials"}},
                "authorships": [{"author": {"display_name": "Carol Lin"}}],
                "abstract_inverted_index": {
                    "Machine": [0],
                    "learning": [1],
                    "interatomic": [2],
                    "potentials": [3],
                    "improve": [4],
                    "speed.": [5],
                },
            }
        ]
    }
).encode("utf-8")


class CurationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data, self.old_db, self.old_demo = s.DATA, s.DB, s.DEMO
        s.DATA = Path(self.tmp.name)
        s.DB = s.DATA / "team.sqlite3"
        s.DEMO = False
        s.init()
        with s.db() as c:
            c.execute("INSERT INTO users(id,name,admin) VALUES(1,'tester',1)")
            p = s.default_rules()
            p["topics"]["paper"]["preprints"] = True
            p["profile"] = s.DEFAULT_PROFILE
            s.save_rules(c, 1, p)

    def tearDown(self):
        s.DATA, s.DB, s.DEMO = self.old_data, self.old_db, self.old_demo
        self.tmp.cleanup()

    def test_arxiv_and_openalex_parsers(self):
        ax = list(sources.arxiv_feed(ARXIV_XML, "arXiv · 材料与力场前沿", "paper"))
        self.assertEqual(len(ax), 1)
        self.assertEqual(ax[0]["journal"], "arXiv:2612.26150")
        self.assertTrue(ax[0]["preprint"])
        self.assertEqual(ax[0]["evidence"], "论文摘要")
        self.assertIn("8.8x", ax[0]["excerpt"])

        oa = list(sources.openalex_feed(OPENALEX_JSON, "OpenAlex · 顶刊材料与力场", "paper"))
        self.assertEqual(len(oa), 1)
        self.assertEqual(oa[0]["doi"], "10.1038/s41524-026-00001-x")
        self.assertEqual(oa[0]["journal"], "npj Computational Materials")
        self.assertEqual(oa[0]["excerpt"], "Machine learning interatomic potentials improve speed.")

    def test_two_stage_curation_and_memory(self):
        with s.db() as c:
            d1 = s.put(c, list(sources.arxiv_feed(ARXIV_XML, "arXiv", "paper"))[0], 0, "arxiv")
            d2 = s.put(c, list(sources.openalex_feed(OPENALEX_JSON, "OpenAlex", "paper"))[0], 0, "openalex")

        fake_reply = json.dumps(
            {
                "dedupe_note": "已核对近21天记录，以下1条无重叠。",
                "picked": [{"id": d1, "reason": "MLIP推理加速新方法"}],
                "rejected": [{"title": "Fine-tuning MLIP", "source": "npj", "reason": "系统评测非新架构"}],
            },
            ensure_ascii=False,
        )
        fake_cfg = {"provider": "custom", "baseUrl": "https://example.com/v1", "model": "test-m", "apiKey": "k"}
        with (
            patch("labbrief.llm.load_config", return_value=fake_cfg),
            patch("labbrief.llm.configured", return_value=True),
            patch("labbrief.recommendations.editor.model", return_value=fake_reply),
        ):
            cur = editor.curate_user(1, force=True)
            self.assertIsNotNone(cur)
            self.assertEqual([x["id"] for x in cur["picked"]], [d1])
            self.assertEqual(len(cur["rejected_notes"]), 1)

        with s.db() as c:
            items, rej = editor.selection(c, 1)
            self.assertEqual([x["id"] for x in items], [d1])
            self.assertEqual(items[0]["reason"], "MLIP推理加速新方法")
            self.assertIn(d2, rej)
            editor.record_memory(c, 1, items, period="2026-12-18")
            mem = editor.recent_memory(c, 1, before_period="2026-12-19")
            self.assertEqual(len(mem), 1)
            self.assertEqual(mem[0]["ref"], "arXiv:2612.26150")
            self.assertIn(d1, editor.recent_pushed_ids(c, 1, before_period="2026-12-19"))
            editions.record(
                c, 1, "daily", dt.datetime(2026, 12, 19, 8, 0, tzinfo=s.CN), items, "web",
                dedupe_note=cur["dedupe_note"], rejected_notes=cur["rejected_notes"],
            )
            ed = editions.read(c, 1, "2026-12-19", "daily")
            self.assertEqual(ed["dedupeNote"], "已核对近21天记录，以下1条无重叠。")
            self.assertEqual(len(ed["rejectedNotes"]), 1)

    def test_websearch_and_hunyuan_preset(self):
        from labbrief import llm
        from labbrief.feeds import websearch

        self.assertIn("hunyuan", llm.PROVIDERS)
        self.assertEqual(llm.PROVIDERS["hunyuan"]["protocol"], "openai")

        websearch.save_config(
            1,
            engines={
                "tavily": {"enabled": True, "apiKey": "tvly-secret-1234"},
                "bocha": {"enabled": True, "apiKey": "bocha-secret-5678"},
            },
            queries=["MLFF test", "机器学习力场 新进展"],
            days=3,
        )
        self.assertTrue(websearch.configured(1))
        self.assertFalse(websearch.configured(2))
        pub = websearch.public_config(1)
        self.assertEqual(pub["active"], ["tavily", "bocha"])
        self.assertNotIn("tvly-secret-1234", json.dumps(pub))
        self.assertNotIn("bocha-secret-5678", json.dumps(pub))

        fake_en = [
            {
                "title": "HotRelax: One-step crystal relaxation",
                "url": "https://www.nature.com/articles/s41467-026-99999-1",
                "content": "A one-step structure relaxation model built on HotPP with decoupled coordinate-lattice learning achieving high accuracy across five benchmarks.",
                "published_date": "2026-12-21",
            }
        ]
        fake_zh = [
            {
                "title": "华南师大团队发表一步式结构弛豫模型",
                "url": "https://news.scnu.edu.cn/hotrelax-2026",
                "content": "华南师大与南京大学联合团队报道了 HotRelax 模型。",
                "datePublished": "2026-12-21",
            }
        ]
        with (
            patch("labbrief.feeds.websearch._query_tavily", return_value=fake_en) as m_tav,
            patch("labbrief.feeds.websearch._query_bocha", return_value=fake_zh) as m_boc,
        ):
            n = websearch.search_for_user(1, force=True)
            self.assertEqual(n, 2)
            m_tav.assert_called_once()
            m_boc.assert_called_once()
        with s.db() as c:
            u1_docs = s.visible(c, 1)
            u2_docs = s.visible(c, 2)
            self.assertEqual(len(u1_docs), 2)
            self.assertEqual(len(u2_docs), 0)
            pool, _ = editor.candidate_pool(c, 1, items=u1_docs)
            self.assertEqual(len(pool), 2)
        websearch.clear_config(1, provider="bocha")
        self.assertEqual(websearch.public_config(1)["active"], ["tavily"])
        websearch.clear_config(1)
        self.assertFalse(websearch.configured(1))


if __name__ == "__main__":
    unittest.main()
