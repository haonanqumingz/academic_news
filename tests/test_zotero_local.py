"""Run the desktop endpoints against a simulated Zotero 10, never a real library."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import requests

import server
from labbrief import config_storage, store as s
from labbrief.zotero import zotero_local as z


def record(key, **data):
    return {"library": {"type": "user"}, "key": key, "data": {"key": key, **data}}


class ZoteroTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.posts = []
        self.sid = "local-test-id"
        self.items = []
        self.folder = "热输运"
        self.outcome = "ok"
        self.remember = False
        self.auth = "A" * 32
        for ctx in (
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True),
            patch.object(server, "COOKIE", "lab_personal"),
            patch.object(z, "_last_target", ("", "")),
            patch.dict(os.environ, LAB_DESKTOP_TOKEN="test-desktop"),
            patch.object(requests.Session, "send", autospec=True, side_effect=self.send),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        with s.db() as c:
            doc = s.put(c, dict(
                title="Thermal transport in SiC", type="paper", doi="10.1234/paper", journal="Journal",
                authors="Smith, Ann; 李明", date="2025", excerpt="private note", evidence="个人摘录",
            ), 1, "manual:1")
        self.url = f"/api/zotero/{doc}/"
        self.api = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1:18488",
            headers={"X-Lab": "1"},
        )
        self.addAsyncCleanup(self.api.aclose)
        self.assertEqual((await self.api.get("/desktop/start?token=test-desktop")).status_code, 303)

    def send(self, session, req, **options):
        self.assertFalse(session.trust_env)
        self.assertFalse(options["allow_redirects"])
        self.assertTrue(req.url.startswith(z.BASE))
        path = req.url[len(z.BASE):].split("?")[0]
        r = requests.Response()
        r.status_code = 200
        r.headers.update({"Zotero-Server-ID": self.sid, "Zotero-API-Version": "3",
                          "Last-Modified-Version": "54"})
        if path:
            self.assertEqual(req.headers["Zotero-Server-ID"], self.sid)
        if req.method == "POST":
            self.posts.append(path)
        if path != "users/0/items":
            self.assertNotIn("Zotero-API-Key", req.headers)
        data = []
        if not path:
            if self.outcome == "offline":
                raise requests.ConnectionError()
            if self.outcome == "legacy":
                del r.headers["Zotero-Server-ID"]
        elif path == "users/0/collections":
            data = [record("CCCCCCCC", name=self.folder, parentCollection="PPPPPPPP"),
                    record("PPPPPPPP", name="科研", parentCollection=False)]
        elif path == "users/0/items/top":
            data = self.items
        elif path == "local/authorize":
            self.assertIn("研讯", json.loads(req.body)["appName"])
            if self.outcome == "deny":
                r.status_code = 403
            data = {"key": self.auth, "remember": self.remember}
        elif path == "users/0/items":
            self.assertEqual(req.headers["Zotero-API-Key"], self.auth)
            self.assertEqual(req.headers["If-Unmodified-Since-Version"], "54")
            self.assertEqual(len(req.headers["Zotero-Write-Token"]), 32)
            if self.outcome == "timeout":
                raise requests.Timeout()
            if self.outcome == "expired":
                r.status_code = 401
            if self.outcome == "changed":
                r.status_code = 412
            item, = json.loads(req.body)
            self.assertNotIn("key", item)
            self.assertNotIn("private note", str(item))
            saved = record("ZZZZZZZZ", **item)
            data = {"success": {"0": saved["key"]}, "successful": {"0": saved}, "failed": {}}
            if self.outcome == "failed":
                data["failed"]["0"] = {"code": 400, "message": "sensitive internal data"}
            elif r.status_code == 200:
                self.items.append(saved)
        elif path == "users/0/items/ZZZZZZZZ":
            data = self.items[0]
            if self.outcome == "wrong":
                data["library"]["type"] = "group"
        else:
            self.fail(path)
        if isinstance(data, list):
            r.headers["Total-Results"] = str(len(data))
        r._content = json.dumps(data).encode()
        return r

    async def prepare(self):
        r = await self.api.post(self.url + "prepare", json={})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    async def save(self, ready, collection="CCCCCCCC"):
        return await self.api.post(self.url + "save", json={
            "preview": ready["preview"], "collection": collection,
        })

    async def test_explicit_target_readback_and_repeat(self):
        ready = await self.prepare()
        self.assertEqual(self.posts, [])
        self.assertEqual(ready["collections"][-1]["name"], "我的文库 / 科研 / 热输运")
        r = await self.save(ready)
        self.assertEqual(r.json()["state"], "saved")
        self.assertNotIn(self.auth, r.text)
        self.assertEqual(self.items[0]["data"]["collections"], ["CCCCCCCC"])
        self.assertFalse(config_storage.user_path("zotero", 1).exists())
        self.assertEqual((await self.save(ready)).json()["state"], "existing")
        self.assertEqual(self.posts, ["local/authorize", "users/0/items"])
        with patch.object(os, "startfile", create=True) as launch:
            self.assertEqual((await self.api.post("/api/zotero/open/ZZZZZZZZ")).status_code, 200)
            self.assertEqual((await self.api.post("/api/zotero/open/bad-key")).status_code, 400)
            launch.assert_called_once_with("zotero://select/library/items/ZZZZZZZZ")

    async def test_check_again_before_save_and_match_only_exact_fields(self):
        self.items.append(record("XXXXYYYY", title="Study of thermal transport in SiC"))
        ready = await self.prepare()
        self.items.append(record("AAAABBBB", title="Different title", DOI="https://doi.org/10.1234/PAPER"))
        self.assertEqual((await self.save(ready)).json()["matchedBy"], "DOI")
        self.items[-1] = record("AAAABBBB", title="Thermal  TRANSPORT in SiC")
        self.assertEqual((await self.prepare())["matchedBy"], "标题")
        self.items[-1]["data"]["DOI"] = "10.1234/other"
        self.assertIn("DOI 不同", (await self.save(ready)).text)
        self.assertFalse(self.posts)

    async def test_stale_preview_and_missing_folder_cannot_write(self):
        ready = await self.prepare()
        self.assertEqual((await self.save(ready, "NOFOLDER")).status_code, 400)
        self.sid = "different-server"
        self.assertEqual((await self.save(ready)).status_code, 400)
        ready = await self.prepare()
        self.folder = "renamed"
        self.assertEqual((await self.save(ready)).status_code, 400)
        self.assertFalse(self.posts)

    async def test_denial_conflict_failure_and_uncertain_writes_are_not_retried(self):
        ready = await self.prepare()
        for outcome in ("deny", "changed", "failed", "timeout", "wrong"):
            with self.subTest(outcome=outcome):
                self.outcome = outcome
                self.posts.clear()
                r = await self.save(ready)
                self.assertEqual(r.status_code, 400)
                self.assertNotIn("sensitive", r.text)
                self.assertNotIn(self.auth, r.text)
                self.assertEqual(self.posts.count("users/0/items"), int(outcome != "deny"))
                if outcome in ("timeout", "wrong"):
                    self.assertIn("无法确认", r.text)

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    async def test_persistent_grant_protected_and_revoked(self):
        self.remember = True
        self.assertEqual((await self.save(await self.prepare(), "")).json()["state"], "saved")
        self.assertEqual(self.items[0]["data"]["collections"], [])
        path = config_storage.user_path("zotero", 1)
        self.assertNotIn(self.auth.encode(), path.read_bytes())
        self.items.clear()
        self.outcome = "expired"
        self.assertIn("已失效", (await self.save(await self.prepare())).text)
        self.assertFalse(path.exists())
        self.assertEqual(self.posts.count("local/authorize"), 1)

    async def test_offline_ris_and_access_control(self):
        for self.outcome in ("offline", "legacy"):
            self.assertEqual((await self.api.post(self.url + "prepare")).status_code, 400)
        ris = (await self.api.get(self.url + "ris")).json()["text"]
        self.assertIn("DO  - 10.1234/paper", ris)
        self.assertNotIn("private note", ris)
        self.assertEqual((await self.api.get("/api/zotero/999/ris")).status_code, 400)
        with patch.object(s, "PERSONAL", False):
            self.assertEqual((await self.api.post(self.url + "prepare")).status_code, 403)
        self.api.cookies.clear()
        self.assertEqual((await self.api.post(self.url + "prepare")).status_code, 401)
        self.assertFalse(self.posts)
