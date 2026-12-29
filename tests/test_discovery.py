"""Public metadata, local-only feedback and the relationship detail view."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import mobile_push
import server
from labbrief import store as s
from labbrief.feeds import related
from labbrief.notifications import delivery, mobile_evidence
from labbrief.recommendations import discovery, editor


def paper(suffix, **kwargs):
    doi = "10.1234/" + suffix
    return dict({"type": "paper", "title": "Urban ecology " + suffix,
                 "doi": doi, "url": "https://doi.org/" + doi, "journal": "City Science",
                 "date": s.now().date().isoformat(), "excerpt": "Urban ecology and parks",
                 "source": "OpenAlex", "evidence": "论文摘要"}, **kwargs)


def hit(suffix, seed="parks", kind="citation", **kwargs):
    return paper(suffix, related=[{"kind": kind, "doi": "10.1234/" + seed}], **kwargs)


class DiscoveryTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for ctx in (
            patch.dict(os.environ, LAB_MODE="personal", LAB_HOME=str(home), LAB_DESKTOP_TOKEN="offline",
                       LAB_WEB_CATCHUP="1", LAB_JOBS="0", LAB_SEND="0"),
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True),
            patch("labbrief.llm.load_config", return_value=None),
            patch("requests.sessions.Session.send", side_effect=AssertionError("offline")),
            patch.object(editor, "trigger_enrich_user"),
            patch.object(mobile_push, "_preferences", return_value=("", False, "links")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        with s.db() as c:
            p = s.rules(c, 1)
            p["topics"]["paper"]["any"] = ["urban ecology"]
            s.save_rules(c, 1, p)
            self.seed = s.put(c, paper("parks", searchHits=["urban ecology"]), 0, "openalex")
        self.api = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1:18780",
            headers={"X-Lab": "1"})
        self.addAsyncCleanup(self.api.aclose)
        self.assertEqual((await self.api.get("/desktop/start?token=offline")).status_code, 303)

    async def configure(self, citations=True, similar=True):
        with s.db() as c:
            p = s.rules(c, 1)
        r = await self.api.post("/api/rules", json=dict(p, track_citations=citations, find_similar=similar))
        self.assertEqual(r.status_code, 200, r.text[:90])

    async def test_automatic_tracking_filters_feedback_and_rotates_without_reposting(self):
        with s.db() as c:
            s.activity(c, 1, self.seed, "save")
            dismissed = s.put(c, paper("dismissed"), 0, "openalex")
            s.activity(c, 1, dismissed, "save")
            s.mark_reading(c, 1, dismissed, "dismiss")
            low = s.put(c, paper("low"), 0, "openalex")
            s.mark_reading(c, 1, low, "read")
            s.rate_paper(c, 1, low, 2)
        with patch.object(related, "read_related", return_value=[hit("later")]) as read:
            discovery.refresh()
            read.assert_not_called()
            await self.configure(True, False)
            with patch.object(editor, "read_source", return_value=[]), patch("labbrief.feeds.wxfeeds.refresh_all"):
                self.assertTrue(editor.refresh())
            discovery.refresh()
            read.assert_called_once_with(["10.1234/parks"], citations=True, similar=False)
        view = (await self.api.get("/api/dashboard")).json()
        self.assertEqual(view["discovery"]["count"], 1)
        self.assertEqual(view["discovery"]["last"]["count"], 1)
        new = next(v for v in view["items"] if v["doi"].endswith("/later"))
        self.assertEqual(new["related"], hit("later")["related"])
        self.assertIn("urban ecology", new["matchReason"])
        with s.db() as c:
            self.assertEqual(len(mobile_evidence.public_papers(c, [new], "", mobile_push._link, recheck=True)), 1)
            c.execute("UPDATE switches SET enabled=0 WHERE code='openalex'")
            self.assertFalse(mobile_evidence.public_papers(c, [new], "", mobile_push._link, recheck=True))

    async def test_private_evidence_never_becomes_a_seed(self):
        await self.configure()
        with s.db() as c:
            s.put(c, paper("parks", related=hit("later")["related"]), 1, "ris")
            s.activity(c, 1, self.seed, "save")
            self.assertFalse(s.require_doc(c, 1, self.seed)["canDiscover"])
        with patch.object(related, "read_related") as read:
            discovery.refresh()
            self.assertEqual((await self.api.post("/api/related/1")).status_code, 400)
            read.assert_not_called()

    async def test_manual_links_merge_and_do_not_bypass_filters(self):
        with s.db() as c:
            local = s.put(c, paper("later"), 0, "openalex")
            s.put(c, paper("later"), 0, "journal-1234-5679")
        unexpected = hit("other", title="Unrelated study", excerpt="Other")
        with patch.object(related, "read_related", side_effect=[
            [hit("later"), unexpected], [hit("later", kind="similar", excerpt="", evidence="仅题录")]
        ]) as read:
            for _ in range(2):
                result = await self.api.post("/api/related/1")
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["ids"][0], local)
            read.assert_called_with(["10.1234/parks"])
        view = (await self.api.get("/api/dashboard")).json()
        seed, later, other = sorted(view["items"], key=lambda x: x["id"])
        self.assertEqual(seed["searchHits"], ["urban ecology"])
        self.assertEqual(len(later["channels"]), 3)
        self.assertEqual({r["kind"] for r in later["related"]}, {"citation", "similar"})
        self.assertFalse(other["libraryMatch"])
        self.assertNotIn(other["id"], [v["id"] for v in view["personal"]])
        with s.db() as c:
            saved = c.execute("SELECT payload FROM evidence WHERE doc=? AND source=?",
                              (local, discovery.CODE)).fetchone()[0]
            self.assertIn("Urban ecology and parks", saved)

    async def test_zotero_matching_only_supplies_public_doi_when_enabled(self):
        await self.configure()
        with patch.object(editor, "learning_signals", return_value={self.seed: (3, ["local"])}), \
             patch.object(related, "read_related", return_value=[]) as read:
            discovery.refresh()
            read.assert_called_once_with(["10.1234/parks"], citations=False, similar=True)

    async def test_disabled_platform_and_network_failure(self):
        await self.configure()
        with s.db() as c:
            s.mark_reading(c, 1, self.seed, "read")
            c.execute("UPDATE switches SET enabled=0 WHERE code='openalex'")
        with patch.object(related, "read_related", side_effect=ValueError("private")) as read:
            discovery.refresh()
            self.assertEqual((await self.api.post("/api/related/1")).status_code, 400)
            read.assert_not_called()
            with s.db() as c:
                c.execute("UPDATE switches SET enabled=1 WHERE code='openalex'")
            discovery.refresh()
            error = (await self.api.get("/api/dashboard")).json()["discovery"]["last"]["error"]
            self.assertNotIn("private", error)
            self.assertIn("ValueError", error)

    async def test_failed_automatic_lookup_retries_once_in_morning_window(self):
        await self.configure()
        at = s.now().replace(hour=7, minute=30, second=0, microsecond=0)
        with s.db() as c:
            s.activity(c, 1, self.seed, "save")
        with patch.object(related, "read_related", side_effect=[TimeoutError(), [hit("later")]]) as read:
            with patch.object(s, "now", return_value=at):
                discovery.refresh()
                discovery.refresh()
                self.assertEqual(read.call_count, 1)
            retry = at.replace(minute=50)
            with patch.object(s, "now", return_value=retry):
                delivery.retry_morning_sources(retry)
                delivery.retry_morning_sources(retry)
                self.assertEqual(read.call_count, 2)
        with s.db() as c:
            self.assertEqual(discovery.status(c, {}, {}, {}, None)["last"]["count"], 1)

    async def test_details_and_tracking_controls_in_browser(self):
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            self.skipTest("Playwright is not installed")
        errors = []

        async def intercept(route):
            request = route.request
            base = str(self.api.base_url).rstrip("/")
            if not request.url.startswith(base + "/"):
                return await route.abort()
            path = request.url[len(base):]
            if path == "/api/reading/check":
                return await route.fulfill(json={"items": {}})
            reply = await self.api.request(request.method, path, json=request.post_data_json)
            await route.fulfill(status=reply.status_code, body=reply.content,
                                content_type=reply.headers.get("content-type", ""))

        async with async_playwright() as pw:
            if not Path(pw.chromium.executable_path).is_file():
                self.skipTest("Playwright Chromium is not installed")
            browser = await pw.chromium.launch()
            try:
                page = await browser.new_page(viewport={"width": 1160, "height": 810})
                page.set_default_timeout(4500)
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.route("**/*", intercept)
                await page.goto(str(self.api.base_url).rstrip("/") + "/")
                await page.click('.masthead-nav [data-nav="library"]')
                await page.click('.entry-body .paper-trace summary')
                await page.wait_for_selector(".entry-body .trace-body:has-text('检索词命中')")
                await page.click('.entry-body .entry-title-btn')
                with patch.object(related, "read_related", return_value=[hit("later"), hit("other", kind="similar")]):
                    await page.click('[data-act="related:1"]')
                    await page.wait_for_selector('.trace-group[open]:has-text("引用本篇")')
                    self.assertEqual(await page.locator(".trace-group").count(), 2)
                await page.click('.trace-group [data-act="detail:2"]')
                await page.click('#modal .paper-trace summary')
                await page.wait_for_selector('#modal .trace-body:has-text("本文引用了")')
                await page.set_viewport_size({"width": 390, "height": 800})
                self.assertTrue(await page.evaluate("document.querySelector('dialog').scrollWidth <= document.querySelector('dialog').clientWidth"))
                await page.keyboard.press("Escape")
                await page.set_viewport_size({"width": 1160, "height": 810})
                await page.click('.masthead-nav [data-nav="prefs"]')
                await page.click('.tracking-options summary')
                await page.check('[data-toggle="track_citations"]')
                await page.check('[data-toggle="find_similar"]')
                async with page.expect_response("**/api/rules?**") as response:
                    await page.click('[data-act="saveRules"]')
                reply = await response.value
                self.assertTrue(reply.ok, (await reply.text())[:260])
                with s.db() as c:
                    self.assertTrue(s.rules(c, 1)["find_similar"] and s.rules(c, 1)["track_citations"])
                # Saving also refreshes the dashboard. Navigation is busy until that finishes.
                await page.locator('#toast:has-text("个人订阅已保存")').wait_for()
                await page.click('.settings-nav [data-act="go:wechat"]')
                await page.click('.subscription-how summary')
                await page.wait_for_selector('.subscription-how:has-text("订阅此 RSS") li')
                self.assertEqual(errors, [])
            finally:
                await browser.close()
