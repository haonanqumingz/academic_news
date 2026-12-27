"""Explicit single-paper actions in an isolated profile, without launching any apps."""

import asyncio
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import httpx
import requests

import server
from labbrief import store as s
from labbrief.feeds import sources
from labbrief.papers import open_access, paper_actions


class CoverRedirect(unittest.TestCase):
    def test_stop_before_following_redirect_to_pdf(self):
        page = requests.Response()
        page.status_code = 302
        page.url = "https://journal.example/article"
        page.headers["Location"] = "/full?format=pdf"
        page._content_consumed = True
        page._content = b""
        with patch.object(requests.adapters.HTTPAdapter, "send", side_effect=[page, AssertionError()]) as send:
            self.assertEqual(sources.fetch_article_image(page.url), "")
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0].url, page.url)


class PaperActions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        self.home = Path(enter(tempfile.TemporaryDirectory())).resolve()
        enter(patch.dict(os.environ, LAB_DESKTOP_TOKEN="test", LAB_MODEL=""))
        enter(patch.multiple(s, DATA=self.home, DB=self.home / "personal.sqlite3", DEMO=False, PERSONAL=True))
        enter(patch.object(server, "COOKIE", "lab_personal"))
        enter(patch.object(server.app.state, "papers", paper_actions.PaperChoices()))
        self.start = enter(patch("os.startfile", create=True))
        self.folder = enter(patch.object(server.app.state, "pick_folder", create=True, return_value=str(self.home)))
        self.choose = enter(patch.object(server.app.state, "pick_pdf", create=True, return_value=""))
        self.response = requests.Response()
        self.response.status_code = 200
        self.response._content_consumed = True
        self.response._content = b"%PDF-1.4\nsynthetic sample\n%%EOF"
        self.fetch = enter(patch.object(requests.Session, "send", autospec=True, return_value=self.response))
        self.zotero = enter(patch("labbrief.zotero.zotero_local.status_many", return_value={
            "1": {"state": "existing", "key": "LOCAL001", "pdf": False}}))
        self.attach = enter(patch("labbrief.zotero.zotero_local.attach_pdf"))
        enter(patch("labbrief.recommendations.editor.trigger_enrich_user"))
        s.init()
        with s.db() as c:
            for i, doi in enumerate(("10.48550/arXiv.2203.03824", "10.1234/test"), 1):
                s.put(c, dict(type="paper", title=f"Paper {i}", doi=doi), 1, "manual")
            s.put(c, dict(type="paper", title="Not visible"), 2, "manual")
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://127.0.0.1:18488/api/reading/", headers={"X-Lab": "1"})
        self.addAsyncCleanup(self.api.aclose)
        await self.api.get("http://127.0.0.1:18488/desktop/start?token=test")

    async def mark(self, action, doc=1):
        response = await self.api.post(self.api.base_url.join(f"/api/item/{doc}/{action}"), json={})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["ok"])

    async def offer(self):
        response = await self.api.post("oa/1", json={})
        self.assertEqual(response.status_code, 200, response.text)
        return {"ticket": response.json()["links"][0]["ticket"]}

    async def test_only_wanted_papers_allow_full_text_actions(self):
        with patch("labbrief.papers.open_access.lookup", return_value={"state": "missing"}) as lookup:
            for actions in ((), ("save",), ("want", "read"), ("want", "unmark"), ("want", "dismiss")):
                with self.subTest(actions=actions):
                    for action in actions:
                        await self.mark(action, 2)
                    for route, body in (("oa/2", {}), ("institution/2", {"browser": "default"}),
                                        ("download/2", {"ticket": "a" * 48})):
                        self.assertEqual((await self.api.post(route, json=body)).status_code, 403, route)
            lookup.assert_not_called()
        self.fetch.assert_not_called()
        self.start.assert_not_called()
        self.folder.assert_not_called()
        self.attach.assert_not_called()

    async def test_marking_wanted_does_not_request_full_text(self):
        with patch("labbrief.papers.open_access.lookup") as lookup:
            await self.mark("want")
            await self.api.get(self.api.base_url.join("/api/dashboard"))
            lookup.assert_not_called()
        self.fetch.assert_not_called()
        self.start.assert_not_called()
        self.folder.assert_not_called()
        self.attach.assert_not_called()

    async def test_revoked_offer_stays_invalid_after_wanting_again(self):
        await self.mark("want")
        for action in ("unmark", "read", "dismiss"):
            offer = await self.offer()
            await self.mark(action)
            if action == "dismiss":
                await self.mark("restore")
            await self.mark("want")
            self.assertEqual((await self.api.post("download/1", json=offer)).status_code, 400)
        self.folder.assert_not_called()
        self.fetch.assert_not_called()

    async def test_restoring_interest_does_not_reauthorize_the_download(self):
        await self.mark("want")
        offer = await self.offer()
        for action in ("dismiss", "restore"):
            await self.mark(action)
            self.assertEqual((await self.api.post("download/1", json=offer)).status_code, 403)
            self.assertEqual((await self.api.post("oa/1")).status_code, 403)
            self.assertEqual((await self.api.post("institution/1", json={"browser": "default"})).status_code, 403)
        self.folder.assert_not_called()
        self.start.assert_not_called()
        self.fetch.assert_not_called()

    async def test_revoking_want_during_folder_selection_prevents_download(self):
        loop = asyncio.get_running_loop()

        def pick_folder():
            for action in actions:
                asyncio.run_coroutine_threadsafe(self.mark(action), loop).result(timeout=5)
            return str(self.home)

        self.folder.side_effect = pick_folder
        for actions, status in ((("unmark",), 403), (("unmark", "want"), 400), (("dismiss",), 403)):
            with self.subTest(actions=actions):
                await self.mark("want")
                offer = await self.offer()
                response = await self.api.post("download/1", json=offer)
                self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(self.folder.call_count, 3)
        self.fetch.assert_not_called()
        self.assertFalse(list(self.home.glob("*.pdf")))

    async def test_marking_read_during_transfer_discards_temporary_pdf(self):
        await self.mark("want")
        offer = await self.offer()
        downloads = self.home / "downloads"
        downloads.mkdir()
        self.folder.return_value = str(downloads)

        def fetch(url, stream):
            stream.write(self.response._content)
            with s.db() as c:
                s.mark_reading(c, 1, 1, "read")

        with patch("labbrief.papers.paper_pdf._fetch", side_effect=fetch) as transfer:
            response = await self.api.post("download/1", json=offer)
            transfer.assert_called_once()
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(list(downloads.iterdir()), [])
        self.fetch.assert_not_called()

    async def test_one_explicit_download_only_after_selection(self):
        await self.api.get("http://127.0.0.1:18488/api/dashboard")
        await self.api.post("check", json={"ids": [1]})
        await self.mark("want")
        await self.mark("want", 2)
        await self.mark("save")
        await self.mark("unsave")
        offer = await self.offer()
        self.fetch.assert_not_called()
        self.folder.assert_not_called()
        self.start.assert_not_called()
        self.attach.assert_not_called()
        self.assertEqual((await self.api.post("download/2", json=offer)).status_code, 400)
        self.assertEqual((await self.api.post("pdf/1/attach", json=offer)).status_code, 400)
        self.assertEqual((await self.api.post("download/1", json=dict(offer, url="https://other.org"))).status_code, 422)
        self.folder.assert_not_called()
        self.folder.return_value = ""
        self.assertEqual((await self.api.post("download/1", json=offer)).json(), {"cancelled": True})
        self.fetch.assert_not_called()
        self.folder.return_value = str(self.home)
        result = (await self.api.post("download/1", json=offer)).json()
        self.assertEqual((self.home / result["name"]).read_bytes(), self.response._content)
        self.assertEqual((await self.api.post("download/1", json=offer)).status_code, 400)
        self.fetch.assert_called_once()
        self.assertEqual(self.fetch.call_args.args[1].url, "https://arxiv.org/pdf/2203.03824")
        self.attach.assert_not_called()

    async def test_failed_and_expired_choices_are_never_replayed(self):
        await self.mark("want")
        with patch("labbrief.papers.paper_actions.monotonic", return_value=1):
            offer = await self.offer()
        with patch("labbrief.papers.paper_actions.monotonic", return_value=902):
            self.assertEqual((await self.api.post("download/1", json=offer)).status_code, 400)
        self.folder.assert_not_called()
        offer = await self.offer()
        self.response.status_code = 503
        for _ in range(2):
            self.assertEqual((await self.api.post("download/1", json=offer)).status_code, 400)
        self.fetch.assert_called_once()
        self.assertFalse(list(self.home.glob("*.pdf")))
        self.assertFalse(list(self.home.glob("*.part")))

    def test_cover_extraction_does_not_fetch_paper_pdfs(self):
        for url in ("https://arxiv.org/pdf/2203.03824", "https://www.nature.com/articles/sample.pdf",
                    "https://journal.org/article?format=PDF", "https://journal.org/item?type=pdf",
                    "https://journal.org/article%2Epdf", "https://journal.org/download?file=article.pdf",
                    "https://europepmc.org/articles/PMC123?pdf=render", "https://journal.org/doi/epdf/10.1/test"):
            self.assertEqual(sources.fetch_article_image(url), "")
        self.fetch.assert_not_called()

    async def test_browser_handoff_only_uses_article_page(self):
        await self.mark("want", 2)
        for browser, url in (("default", "https://doi.org/10.1234/test"),
                             ("edge", "microsoft-edge:https://doi.org/10.1234/test")):
            r = await self.api.post("institution/2", json={"browser": browser})
            self.assertEqual(r.json(), {"opened": True})
            self.start.assert_called_with(url)
        for data in ({"browser": "powershell"}, {"browser": "default", "url": "file:///example"}):
            self.assertEqual((await self.api.post("institution/2", json=data)).status_code, 422)
        self.assertEqual(self.start.call_count, 2)
        for url in ("https://localhost/x", "file:///foo", "https://example.org/a?token=private",
                    "https://example.org/a.pdf", "javascript:alert(1)"):
            with self.assertRaises(ValueError):
                open_access.article_url(dict(type="paper", url=url))
        self.start.side_effect = OSError("private")
        r = await self.api.post("institution/2", json={"browser": "edge"})
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("private", r.text)
        self.fetch.assert_not_called()
        self.attach.assert_not_called()

    async def test_local_pdf_is_linked_only_after_separate_confirmation(self):
        self.assertEqual((await self.api.post("pdf/1/pick")).json(), {"cancelled": True})
        target = self.home / "选择的文件.pdf"
        target.write_bytes(self.response._content)
        self.choose.return_value = str(target)
        first = (await self.api.post("pdf/1/pick")).json()
        preview = (await self.api.post("pdf/1/pick")).json()
        self.assertEqual(preview["mode"], "linked_file")
        self.assertEqual(preview["name"], target.name)
        self.assertEqual(preview["key"], "LOCAL001")
        self.assertNotIn(str(self.home), str(preview))
        offer = {"ticket": preview["ticket"]}
        for route, data in (("pdf/1/attach", {"ticket": first["ticket"]}), ("pdf/2/attach", offer)):
            self.assertEqual((await self.api.post(route, json=data)).status_code, 400)
        self.assertEqual((await self.api.post("download/1", json=offer)).status_code, 403)
        self.attach.assert_not_called()
        self.assertTrue((await self.api.post("pdf/1/attach", json=offer)).json()["ok"])
        self.assertEqual((await self.api.post("pdf/1/attach", json=offer)).status_code, 400)
        self.attach.assert_called_once()
        self.assertEqual(self.attach.call_args.args[1:], (target, "LOCAL001"))
        self.assertEqual(self.attach.call_args.kwargs["expected_stat"].st_size, target.stat().st_size)
        await self.mark("want")
        local = (await self.api.post("pdf/1/pick")).json()
        self.assertEqual((await self.api.post("download/1", json={"ticket": local["ticket"]})).status_code, 400)
        self.folder.assert_not_called()
        self.fetch.assert_not_called()

    async def test_existing_or_unverified_pdf_blocks_selection(self):
        for status in (dict(state="missing"), dict(state="unknown"),
                       dict(state="existing", pdf=None), dict(state="existing", pdf=True)):
            self.zotero.return_value = {"1": status}
            self.assertEqual((await self.api.post("pdf/1/pick")).status_code, 400)
        self.choose.assert_not_called()

    async def test_personal_session_and_visible_paper_required(self):
        self.assertEqual((await self.api.post("institution/3", json={"browser": "default"})).status_code, 400)
        self.assertEqual((await self.api.post("download/3", json={"ticket": "a" * 48})).status_code, 400)
        self.assertEqual((await self.api.post("oa/999")).status_code, 400)
        self.assertEqual((await self.api.post("pdf/1/pick", headers={"X-Lab": ""})).status_code, 403)
        with patch.object(s, "PERSONAL", False):
            self.assertEqual((await self.api.post("pdf/1/pick")).status_code, 403)
        self.api.cookies.clear()
        self.assertEqual((await self.api.post("institution/1", json={"browser": "default"})).status_code, 401)
        self.start.assert_not_called()
        self.choose.assert_not_called()
        self.fetch.assert_not_called()
