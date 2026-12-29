"""Personal-only API, local note preservation and linkage, with no external I/O."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

import httpx

import server
from labbrief import store as s
from labbrief.papers import reading_notes


class ReadingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory(dir=s.ROOT)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.vault = self.home / "测试 库"
        (self.vault / ".obsidian").mkdir(parents=True)
        registry = self.home / "obsidian" / "obsidian.json"
        registry.parent.mkdir()
        registry.write_text(json.dumps({"vaults": {"v": {"path": str(self.vault)}}}), encoding="utf-8")
        self.notes = self.vault / "研讯文献"
        for ctx in (
            patch.dict(os.environ, LAB_MODE="personal", APPDATA=str(self.home), LAB_DESKTOP_TOKEN="launch"),
            patch.multiple(s, DATA=self.home, DB=self.home / "personal.sqlite3", PERSONAL=True, DEMO=False),
            patch.object(server, "COOKIE", "lab_personal"),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
            patch("mobile_push._post", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        launch = patch("os.startfile", create=True)
        self.launch = launch.start()
        self.addCleanup(launch.stop)
        lookup = patch("labbrief.zotero.zotero_local.status_many")
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)
        self.lookup.return_value = {"1": {"state": "existing", "key": "ABCD1234", "pdf": True}}
        s.init()
        self.api = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1:18488",
            headers={"X-Lab": "1"},
        )
        self.addAsyncCleanup(self.api.aclose)
        await self.api.get("/desktop/start?token=launch")
        self.item = {"title": "SiC test: ![[image]]", "topic": "paper", "doi": "10.1234/abcd",
                     "excerpt": "私有摘录 ![x](https://example.org) <img>\n## Heading"}
        self.assertEqual((await self.api.post("/api/submit", json=self.item)).json(), {"id": 1})

    async def configure(self, folder):
        return await self.api.post("/api/reading/notes", json={"folder": str(folder)})

    async def check(self):
        data = await self.api.post("/api/reading/check", json={"ids": [1, 1]})
        return data.json()["items"]["1"]

    async def test_select_create_reopen_and_disconnect(self):
        initial = (await self.api.get("/api/reading/settings")).json()
        self.assertEqual(initial["notes"]["vaults"], [str(self.vault)])
        self.assertEqual(initial["mobile"], {"configured": False, "enabled": False, "last": None})
        self.assertEqual((await self.check())["note"]["state"], "unconfigured")
        self.assertEqual(len(self.lookup.call_args.args[0]), 1)
        self.assertEqual((await self.api.post("/api/reading/note/1")).status_code, 400)
        with patch.object(server.app.state, "pick_folder", return_value=str(self.vault), create=True):
            self.assertEqual((await self.api.post("/api/reading/pick")).json()["folder"], str(self.vault))
        self.assertEqual((await self.configure(self.vault)).json()["folder"], str(self.notes))
        self.assertFalse(self.notes.exists())
        s.init()
        item = await self.check()
        self.assertTrue(item["zotero"]["pdf"])
        self.assertEqual(item["note"]["state"], "missing")
        data = (await self.api.get("/api/reading/export/1")).json()
        self.assertIn("zotero://select/library/items/ABCD1234", data["text"])
        self.assertIn("https://doi.org/10.1234/abcd", data["text"])
        self.assertIn("私有摘录", data["text"])
        self.assertNotIn("![x]", data["text"])
        self.assertNotIn("<img>", data["text"])
        self.assertNotIn("\n## Heading", data["text"])
        self.assertFalse(self.notes.exists())
        result = (await self.api.post("/api/reading/note/1")).json()
        self.assertEqual(result, {"name": data["filename"], "state": "created", "opened": True})
        path = self.notes / result["name"]
        self.assertEqual(path.read_text(encoding="utf-8"), data["text"])
        self.assertEqual(unquote(self.launch.call_args.args[0]), "obsidian://open?path=" + str(path))
        path.write_text(data["text"] + "个人补充", encoding="utf-8")
        original = path.read_bytes()
        self.assertEqual((await self.check())["note"]["state"], "found")
        self.assertEqual((await self.api.post("/api/reading/note/1")).json()["state"], "opened")
        self.assertFalse((await self.configure("")).json()["configured"])
        self.assertEqual(path.read_bytes(), original)

    async def test_match_metadata_and_avoid_conflicts(self):
        self.notes.mkdir()
        await self.configure(self.notes)
        (self.notes / "内层").mkdir()
        for location in (self.vault, self.notes / "内层"):
            (location / "其他.md").write_text("---\ndoi: 10.1234/abcd\n---", encoding="utf-8")
        p = self.notes / "手动笔记.md"
        p.write_text("---\ndoi: 10.1234/other\n---\n# " + self.item["title"] +
                     "\n文献提到了 10.1234/abcd", encoding="utf-8")
        self.assertEqual((await self.check())["note"]["state"], "missing")
        for section in ("## References", "```markdown"):
            p.write_text(f"# 其他论文\n\n{section}\n- **DOI**　10.1234/abcd", encoding="utf-8")
            self.assertEqual((await self.check())["note"]["state"], "missing")
        p.write_text('---\nDOI: "https://doi.org/10.1234/ABCD" # cite\n---', encoding="utf-8-sig")
        self.assertEqual((await self.check())["note"]["name"], p.name)
        (self.notes / "旧版笔记.md").write_text("# 原题\n\n- **DOI**　10.1234/abcd", encoding="utf-8")
        self.assertEqual((await self.check())["note"]["state"], "unknown")
        self.assertEqual((await self.api.post("/api/reading/note/1")).status_code, 400)
        self.launch.assert_not_called()

    async def test_reject_sensitive_fallback_title(self):
        url = "https://example.org/story?token=private"
        with self.assertRaisesRegex(ValueError, "原始题名"):
            reading_notes.render({"id": 2, "code": "R0002", "title": url, "url": url})

    async def test_title_only_and_restored_directory(self):
        await self.configure(self.vault)
        obj = {"id": 1, "code": "R0001", "title": "SiC\u202ethermal"}
        reading_notes.save_or_open(obj)
        self.assertEqual(reading_notes.status_many([obj])["1"]["state"], "found")
        with s.db() as c:
            c.execute("UPDATE reading_folder SET path=?", (str(self.vault / ".obsidian"),))
        self.assertEqual(reading_notes.status_many([obj])["1"]["state"], "unknown")
        with self.assertRaises(ValueError):
            reading_notes.save_or_open(obj)

    async def test_offline_export_and_filename_conflict(self):
        self.lookup.return_value = {"1": {"state": "unknown", "pdf": None}}
        await self.configure(self.vault)
        record = (await self.api.get("/api/reading/export/1")).json()
        self.assertNotIn("zotero://", record["text"])
        self.notes.mkdir()
        target = self.notes / record["filename"]
        target.write_text("请保留原文", encoding="utf-8")
        self.assertEqual((await self.api.post("/api/reading/note/1")).status_code, 400)
        self.assertEqual(target.read_text(encoding="utf-8"), "请保留原文")
        self.launch.assert_not_called()

    async def test_folder_and_visibility_boundaries(self):
        for bad in ["relative", self.vault / ".obsidian", self.home / "missing", self.vault / "..",
                    r"\\server\share\folder", self.home.anchor]:
            self.assertEqual((await self.configure(bad)).status_code, 400, str(bad))
        for ids in ([], [1] * 11, [True], [-1], [2**64]):
            self.assertEqual((await self.api.post("/api/reading/check", json={"ids": ids})).status_code, 422)
        self.assertEqual((await self.api.post("/api/reading/check", json={"ids": [1, 2]})).status_code, 400)
        self.assertEqual((await self.api.post("/api/reading/note/2")).status_code, 400)
        self.assertEqual((await self.api.get("/api/reading/export/2")).status_code, 400)
        self.lookup.assert_not_called()
        with patch.object(s, "PERSONAL", False):
            self.assertEqual((await self.api.get("/api/reading/settings")).status_code, 403)
            self.assertEqual((await self.api.post("/api/mobile/test")).status_code, 403)
        self.api.cookies.clear()
        self.assertEqual((await self.api.get("/api/reading/settings")).status_code, 401)
        self.assertEqual((await self.api.post("/api/mobile/today")).status_code, 401)

    async def test_personal_reselection_cannot_overwrite_an_archived_edition(self):
        with s.db() as c:
            items = list(s.visible(c, 1).values())
            server.editions.record(c, 1, "daily", s.now(), items, "web")
            server.editor.record_memory(c, 1, items)
            old = [tuple(row) for row in c.execute("SELECT * FROM editions")]
            memory = [tuple(row) for row in c.execute("SELECT * FROM push_memory")]
        with (patch.object(server.llm, "configured", return_value=True),
              patch.object(server.editor, "curate_user", return_value={"picked": []}),
              patch.object(server.editor, "enrich_user"),
              patch.object(server.editor, "selection", return_value=([], {}))):
            self.assertEqual(server.run_curation({"id": 1})["previewIds"], [])
        with s.db() as c:
            self.assertEqual(old, [tuple(row) for row in c.execute("SELECT * FROM editions")])
            self.assertEqual(memory, [tuple(row) for row in c.execute("SELECT * FROM push_memory")])

    async def test_daily_translation_is_personal_explicit_and_server_selected(self):
        day = s.now().date().isoformat()
        url = "/api/edition/daily/" + day
        with s.db() as c:
            doc = s.put(c, dict(type="paper", title="Thermal transport", doi="10.1234/test",
                               excerpt="Heat transport was measured.", evidence="论文摘要"), 0, "openalex")
            server.editions.record(c, 1, "daily", s.now(), list(s.visible(c, 1).values()), "web")
            raw = c.execute("SELECT entries FROM editions").fetchone()[0]
        reply = s.pack({"papers": {"1": {"heading": "热输运", "abstract_zh": "测量了热输运。"}}})
        with (patch.object(server.mobile_push.mobile_review, "_deepseek", return_value=reply) as model,
              patch.object(server.editor, "trigger_enrich_user")):
            self.assertTrue((await self.api.get(url)).json()["canTranslate"])
            self.assertTrue((await self.api.get("/api/dashboard")).json()["today"]["canTranslate"])
            with patch.object(s, "PERSONAL", False):
                self.assertEqual((await self.api.post(url + "/translate")).status_code, 403)
            self.assertEqual((await self.api.post(url + "/translate", headers={"X-Lab": "0"})).status_code, 403)
            self.assertEqual((await self.api.post("/api/edition/daily/absent/translate")).status_code, 400)
            model.assert_not_called()
            result = await self.api.post(url + "/translate", json={"title": "Do not send this"})
            self.assertEqual(result.status_code, 200)
            issue = result.json()
            self.assertFalse(issue["canTranslate"] or issue["guidePending"])
            entries = {item["id"]: item for item in issue["entries"]}
            self.assertNotIn("guide", entries[1])
            self.assertEqual(entries[doc]["guide"]["heading"], "热输运")
            self.assertEqual(entries[doc]["title"], "Thermal transport")
            self.assertEqual((await self.api.get(url)).json(), issue)
            self.assertEqual((await self.api.get("/api/dashboard")).json()["today"], issue)
            self.assertEqual((await self.api.post(url + "/translate")).json(), issue)
            model.assert_called_once()
            self.assertEqual(json.loads(model.call_args.args[1]), {
                "1": {"title": "Thermal transport", "abstract": "Heat transport was measured."}
            })
        with s.db() as c:
            self.assertEqual(raw, c.execute("SELECT entries FROM editions").fetchone()[0])
            self.assertFalse(c.execute("SELECT 1 FROM mobile_push_history").fetchone())
            self.assertFalse(c.execute("SELECT 1 FROM mobile_outbox").fetchone())

    async def test_mobile_controls_do_not_echo_invalid_key(self):
        secret = "SCT" + "sensitive" * 32
        resp = await self.api.post("/api/mobile/config", json={"sendkey": secret, "enabled": False})
        self.assertEqual(resp.status_code, 422)
        self.assertNotIn(secret, resp.text)
        params = {"sendkey": "SCTexample", "enabled": False}
        for method, route in (("configure", "config"), ("test", "test"), ("push_today", "today"), ("clear", "clear")):
            with patch.object(server.mobile_push, method, return_value={"enabled": False}) as mock:
                resp = await self.api.post("/api/mobile/" + route, json=params if route == "config" else {})
                self.assertEqual(resp.json(), {"enabled": False})
                mock.assert_called_once_with(*(["SCTexample", False, "links", False, False, False] if route == "config" else []))
        with patch.object(server.mobile_push, "configure", return_value={"format": "review"}) as save:
            resp = await self.api.post("/api/mobile/config", json={**params, "format": "review"})
            self.assertEqual(resp.json(), {"format": "review"})
            save.assert_called_once_with("SCTexample", False, "review", False, False, False)
            resp = await self.api.post("/api/mobile/config", json={**params, "format": secret})
            self.assertEqual(resp.status_code, 422)
            self.assertNotIn(secret, resp.text)
            save.assert_called_once()
            resp = await self.api.post("/api/mobile/config", json={**params, "wechatSubscriptions": "true"})
            self.assertEqual(resp.status_code, 422)
            save.assert_called_once()
            resp = await self.api.post("/api/mobile/config", json={**params, "wechatPosts": True,
                                                                  "wechatSubscriptions": True})
            self.assertEqual(resp.status_code, 200)
            save.assert_called_with("SCTexample", False, "links", True, True, False)
            resp = await self.api.post("/api/mobile/config", json={**params, "wechatGuides": "true"})
            self.assertEqual(resp.status_code, 422)
            resp = await self.api.post("/api/mobile/config", json={**params, "enabled": True, "format": "deepseek",
                                                                  "wechatPosts": True, "wechatGuides": True})
            self.assertEqual(resp.status_code, 200)
            save.assert_called_with("SCTexample", True, "deepseek", True, False, True)
