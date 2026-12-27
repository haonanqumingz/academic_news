"""Offline tests for per-user BYOK LLM API configuration and Chinese paper summarization."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

import server
from labbrief import llm, store as s
from labbrief.recommendations import editor


def _fake_resp(payload, status_code=200):
    r = MagicMock()
    r.status_code = status_code
    r.ok = 200 <= status_code < 300
    r.json.return_value = payload
    r.text = json.dumps(payload, ensure_ascii=False)
    return r


class LlmTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        for ctx in [
            patch.multiple(s, DATA=self.home, DB=self.home / "team.sqlite3", DEMO=False),
            patch.dict(os.environ, LAB_MODEL="", LAB_LLM_URL="", LAB_LLM_KEY="", LAB_TEAM_PREVIEW="0"),
        ]:
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        with s.db() as c:
            c.executemany(
                "INSERT INTO users(id,name,admin) VALUES(?,?,?)", [(1, "组长", 1), (2, "学生", 0)]
            )
            self.doc_id = s.put(
                c,
                dict(
                    topic="paper",
                    type="paper",
                    source="npj Computational Materials",
                    journal="npj Computational Materials",
                    title="Machine learning interatomic potentials for solid electrolytes",
                    url="https://doi.org/10.1038/s41524-026-00001-x",
                    doi="10.1038/s41524-026-00001-x",
                    date="2026-12-18",
                    excerpt="We develop an equivariant MLFF trained on DFT data to simulate Li-ion diffusion.",
                    evidence="论文摘要",
                ),
                0,
                "npj",
            )

    def test_per_user_config_isolation_and_validation(self):
        with self.assertRaises(ValueError):
            llm.save_config(1, provider="custom", base_url="http://example.com/v1", model="m", api_key="k")
        with self.assertRaises(ValueError):
            llm.save_config(1, provider="deepseek", base_url="", model="deepseek-chat", api_key="")

        pub = llm.save_config(1, provider="deepseek", base_url="", model="deepseek-chat", api_key="sk-secret-12345678")
        self.assertTrue(pub["configured"])
        self.assertEqual(pub["keyHint"], "sk-s…5678")
        self.assertNotIn("sk-secret-12345678", json.dumps(pub))
        self.assertFalse(llm.configured(2))

        # Blank api_key keeps existing key when updating model on same provider
        pub2 = llm.save_config(1, provider="deepseek", base_url="", model="deepseek-reasoner", api_key="")
        self.assertEqual(pub2["model"], "deepseek-reasoner")
        self.assertEqual(llm.load_config(1)["apiKey"], "sk-secret-12345678")

        # Local Ollama requires no key
        oll = llm.save_config(2, provider="ollama", base_url="", model="qwen2.5:7b", api_key="")
        self.assertTrue(oll["configured"])

        llm.clear_config(1)
        self.assertFalse(llm.configured(1))
        self.assertTrue(llm.configured(2))

    def test_protocols_and_think_strip(self):
        # OpenAI compatible
        cfg_oai = {"baseUrl": "https://api.deepseek.com/v1", "model": "deepseek-chat", "protocol": "openai", "apiKey": "k1"}
        with patch("labbrief.llm.requests.post", return_value=_fake_resp({"choices": [{"message": {"content": "<think>plan</think>OK"}}]})) as m:
            self.assertEqual(llm.chat(cfg_oai, "sys", "hi"), "OK")
            self.assertEqual(m.call_args.args[0], "https://api.deepseek.com/v1/chat/completions")
            self.assertEqual(m.call_args.kwargs["headers"]["Authorization"], "Bearer k1")

        # Claude
        cfg_cl = {"baseUrl": "https://api.anthropic.com", "model": "claude-haiku-4-5", "protocol": "claude", "apiKey": "k2"}
        with patch("labbrief.llm.requests.post", return_value=_fake_resp({"content": [{"type": "text", "text": "Hello"}]})) as m:
            self.assertEqual(llm.chat(cfg_cl, "sys", "hi"), "Hello")
            self.assertEqual(m.call_args.args[0], "https://api.anthropic.com/v1/messages")
            self.assertEqual(m.call_args.kwargs["headers"]["x-api-key"], "k2")

        # Gemini native
        cfg_gm = {"baseUrl": "https://generativelanguage.googleapis.com/v1beta", "model": "gemini-2.5-flash", "protocol": "gemini", "apiKey": "k3"}
        with patch("labbrief.llm.requests.post", return_value=_fake_resp({"candidates": [{"content": {"parts": [{"text": "Hi"}]}}]})) as m:
            self.assertEqual(llm.chat(cfg_gm, "sys", "hi"), "Hi")
            self.assertIn("models/gemini-2.5-flash:generateContent", m.call_args.args[0])
            self.assertEqual(m.call_args.kwargs["params"]["key"], "k3")

        # MiMo
        cfg_mm = {"baseUrl": "https://api.xiaomimimo.com/v1", "model": "mimo-v2-flash", "protocol": "mimo", "apiKey": "k4"}
        with patch("labbrief.llm.requests.post", return_value=_fake_resp({"choices": [{"message": {"content": "Yo"}}]})) as m:
            self.assertEqual(llm.chat(cfg_mm, "sys", "hi"), "Yo")
            self.assertEqual(m.call_args.kwargs["headers"]["api-key"], "k4")

    def test_http_summarize_headline_and_member_removal(self):
        with s.db() as c:
            tok1 = s.temp_token(c, 1, "session", 3600)
            tok2 = s.temp_token(c, 2, "session", 3600)

        c1 = TestClient(server.app, base_url="http://127.0.0.1", headers={"X-Lab": "1"}, cookies={server.COOKIE: tok1})
        c2 = TestClient(server.app, base_url="http://127.0.0.1", headers={"X-Lab": "1"}, cookies={server.COOKIE: tok2})

        # User 2 saves their own Qwen key
        r = c2.post(
            "/api/llm/config",
            json={"provider": "qwen", "baseUrl": "", "model": "qwen-plus", "apiKey": "sk-u2-key-9999", "autoDaily": False},
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["configured"])

        # User 1 still has no API configured
        self.assertFalse(c1.get("/api/llm/config").json()["configured"])

        # User 2 summarizes the English paper -> gets Chinese headline + summary
        reply_json = json.dumps(
            {"headline": "固态电解质等变机器学习力场研究", "summary": "本文基于第一性原理数据构建了等变机器学习力场，用于模拟固态电解质中的锂离子扩散。"},
            ensure_ascii=False,
        )
        with (
            patch("labbrief.recommendations.editor.fetch_article_image", return_value=""),
            patch("labbrief.llm.requests.post", return_value=_fake_resp({"choices": [{"message": {"content": reply_json}}]})),
        ):
            res = c2.post(f"/api/doc/{self.doc_id}/summarize", json={})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["headline"], "固态电解质等变机器学习力场研究")

        with s.db() as c:
            doc2 = s.visible(c, 2)[self.doc_id]
            doc1 = s.visible(c, 1)[self.doc_id]
            self.assertEqual(doc2["headline"], "固态电解质等变机器学习力场研究")
            self.assertTrue(doc2["generated"])
            self.assertFalse(doc1.get("generated"))
            rendered = editor.render(dict(doc2, reason="关键词命中"))
            self.assertIn("固态电解质等变机器学习力场研究", rendered)
            self.assertNotIn("Machine learning interatomic potentials", rendered)

        # Removing member 2 clears their LLM API config
        self.assertEqual(c1.post("/api/admin/remove/2", json={}).status_code, 200)
        self.assertFalse(llm.configured(2))

    def test_selection_skips_abstractless_paper_for_recent_abstract(self):
        with s.db() as c:
            no_abs = s.put(
                c,
                dict(
                    topic="paper",
                    type="paper",
                    source="npj Computational Materials",
                    journal="npj Computational Materials",
                    title="Brand new paper without abstract",
                    url="https://doi.org/10.1038/s41524-026-99999-x",
                    doi="10.1038/s41524-026-99999-x",
                    date="2026-12-19",
                    excerpt="",
                    evidence="仅题录",
                ),
                0,
                "npj",
            )
            picks, rejected = editor.selection(c, 1)
            self.assertEqual([p["id"] for p in picks], [self.doc_id])
            self.assertIn("暂无摘要", rejected[no_abs])

    def test_poster_endpoint_and_index_commands(self):
        from labbrief.notifications import wecom

        with s.db() as c:
            tok1 = s.temp_token(c, 1, "session", 3600)
            c.execute("UPDATE users SET wecom='u1' WHERE id=1")
            c.execute("UPDATE switches SET enabled=1 WHERE code IN ('bot','favorites')")
        c1 = TestClient(server.app, base_url="http://127.0.0.1", headers={"X-Lab": "1"}, cookies={server.COOKIE: tok1})
        r = c1.get("/api/poster/daily?scope=mine")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "image/png")
        self.assertTrue(r.content.startswith(b"\x89PNG"))

        with patch.dict(os.environ, LAB_BOT="1"):
            reply = wecom.command(
                {"msgid": "evt-idx-save", "chattype": "single", "from": {"userid": "u1"}, "text": {"content": "收藏 1"}}
            )
            self.assertIn("已收藏第 1 篇", reply)
            card = wecom.command(
                {"msgid": "evt-idx-detail", "chattype": "single", "from": {"userid": "u1"}, "text": {"content": "详情 1"}}
            )
            self.assertIsInstance(card, dict)
            self.assertEqual(card.get("card_type"), "button_interaction")


if __name__ == "__main__":
    unittest.main()
