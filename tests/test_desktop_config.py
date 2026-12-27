"""Offline round trips for the desktop model and search configuration."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from labbrief import llm, store as s
from labbrief.feeds import websearch


class ConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for ctx in (
            patch.multiple(s, DATA=self.home, PERSONAL=True, DEMO=False),
            patch.dict(websearch._SEARCH_CACHE),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_demo_and_team_keep_json(self):
        for demo in (True, False):
            with self.subTest(demo=demo), patch.multiple(s, PERSONAL=False, DEMO=demo):
                llm.save_config(1, provider="deepseek", base_url="", model="m", api_key="fake-model-key")
                websearch.save_config(1, provider="bocha", api_key="fake-search-key")
                for folder, expected in (("llm", "fake-model-key"), ("search", "fake-search-key")):
                    data = (self.home / folder / "user-1.json").read_text(encoding="utf-8")
                    self.assertIn(expected, json.dumps(json.loads(data)))
                self.assertFalse(llm.clear_config(1)["configured"])
                self.assertFalse(websearch.clear_config(1)["configured"])

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_desktop_config_is_entirely_protected_and_clearable(self):
        import win32crypt
        from win32cryptcon import CRYPTPROTECT_UI_FORBIDDEN

        self.assertIsNone(llm.load_config(1))
        self.assertIsNone(websearch.load_config(1))
        self.assertFalse(list(self.home.iterdir()))
        llm.save_config(1, provider="deepseek", base_url="", model="m", api_key="fake-model-key")
        llm.save_config(1, provider="deepseek", base_url="", model="new-model")
        websearch.save_config(1, provider="bocha", api_key="fake-search-key", queries=["test query"])
        websearch.save_config(1, provider="tavily", api_key="other-search-key")
        websearch.clear_config(1, provider="tavily")
        self.assertEqual(llm.load_config(1)["apiKey"], "fake-model-key")
        self.assertEqual(websearch.active_providers(websearch.load_config(1)), ["bocha"])
        for folder, module, key in (("llm", llm, "fake-model-key"), ("search", websearch, "fake-search-key")):
            with self.subTest(folder=folder):
                path = self.home / folder / "user-1.dpapi"
                self.assertEqual(list(path.parent.iterdir()), [path])
                blob = path.read_bytes()
                self.assertNotIn(key.encode(), blob)
                raw = win32crypt.CryptUnprotectData(blob, None, None, None, CRYPTPROTECT_UI_FORBIDDEN)[1]
                self.assertEqual(json.loads(raw), module.load_config(1))
                self.assertNotIn(key, str(module.public_config(1)))
                self.assertFalse(module.clear_config(1)["configured"])
                self.assertFalse(path.exists())

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_desktop_never_uses_plaintext_or_falls_back_on_dpapi_failure(self):
        for folder, module in (("llm", llm), ("search", websearch)):
            base = self.home / folder
            base.mkdir()
            for suffix in ("json", "dpapi"):
                (base / f"user-1.{suffix}").write_text(
                    '{"model":"m","baseUrl":"https://example.org","provider":"bocha","apiKey":"fake"}',
                    encoding="utf-8",
                )
                self.assertIsNone(module.load_config(1))
        with patch.dict(sys.modules, {"win32crypt": None}):
            with self.assertRaisesRegex(ValueError, "Windows"):
                llm.save_config(2, provider="deepseek", base_url="", model="m", api_key="fake")
            with self.assertRaisesRegex(ValueError, "Windows"):
                websearch.save_config(2, provider="bocha", api_key="fake")
        self.assertFalse(list(self.home.rglob("user-2*")))

    def test_failed_replace_keeps_previous_config_and_cleans_unique_temp(self):
        llm.save_config(1, provider="deepseek", base_url="", model="first", api_key="fake")
        path = llm._path(1)
        previous = path.read_bytes()
        unrelated = path.with_suffix(".tmp")
        unrelated.write_bytes(b"untouched")
        with patch.object(Path, "replace", side_effect=PermissionError("busy")):
            with self.assertRaises((OSError, ValueError)):
                llm.save_config(1, provider="deepseek", base_url="", model="second")
        self.assertEqual(path.read_bytes(), previous)
        self.assertEqual(unrelated.read_bytes(), b"untouched")
        self.assertEqual(set(path.parent.iterdir()), {path, unrelated})
