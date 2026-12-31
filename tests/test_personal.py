"""Offline personal desktop checks with an isolated data directory and no live services."""

import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx

import server
from labbrief import store as s
from labbrief.feeds import public_wechat, wechat_articles, wx_directory, wxfeeds
from labbrief.notifications import delivery


class PersonalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for ctx in (
            patch.dict(
                os.environ,
                LAB_MODE="personal", LAB_HOME=str(home), LAB_DESKTOP_TOKEN="offline-launch",
                LAB_JOBS="0", LAB_WEB_CATCHUP="1", LAB_MODEL="", LAB_BOT="0", LAB_SEND="0",
            ),
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True),
            patch.object(server, "COOKIE", "lab_personal"),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        self.api = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1:18488",
            headers={"X-Lab": "1"},
        )
        self.addAsyncCleanup(self.api.aclose)
        self.at = s.now().replace(hour=8, minute=0, second=0, microsecond=0)

    async def open_app(self):
        response = await self.api.get("/desktop/start?token=offline-launch")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/")
        self.assertIn("httponly", response.headers["set-cookie"].lower())
        self.assertIn("samesite=strict", response.headers["set-cookie"].lower())
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertNotIn("offline-launch", response.headers["set-cookie"])

    async def test_data_management_guards(self):
        await self.open_app()
        path = "/api/data/manage"
        form = dict(action="clear", confirm=True, phrase="清空个人数据")
        for change in (dict(phrase=""), dict(confirm=False), dict(action="purge"), dict(path="unexpected"), {}):
            self.assertIn((await self.api.post(path, json={**form, **change})).status_code, [400, 403, 422])
        with patch.dict(os.environ, LAB_TRIAL="1"):
            for endpoint in [path, "/api/data/trial", "/api/mobile/test", "/api/updates/install", "/api/backups"]:
                self.assertEqual((await self.api.post(endpoint, json=form)).status_code, 403)
        with patch.object(server.app.state, "finish_data", side_effect=ValueError("cancel"), create=True):
            self.assertEqual((await self.api.post(path, json=form)).status_code, 400)
        self.assertEqual((await self.api.get("/api/backups")).status_code, 200)

    async def test_from_zotero_to_first_subscription_and_upgrade_ui(self):
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            self.skipTest("Playwright is not installed")
        await self.open_app()
        errors = []
        base = str(self.api.base_url).rstrip("/")

        async def intercept(route):
            r = route.request
            if not r.url.startswith(base + "/"):
                return await route.abort()
            path = r.url[len(base):]
            if path.startswith("/api/admin/refresh") or path == "/api/refresh":
                return await route.fulfill(json={"ok": True})
            if path == "/api/updates/check":
                return await route.fulfill(json=dict(available=True, version="2.10.0", size=65000000, desktop=True))
            if path == "/api/updates/install":
                errors.append("unexpected install")
                return await route.abort()
            reply = await self.api.request(r.method, path, json=r.post_data_json)
            await route.fulfill(status=reply.status_code, body=reply.content,
                                content_type=reply.headers.get("content-type", ""))

        def topics(scope):
            return dict(scope="示例", collection=scope, count=25, limited=False, journals=[], authors=[],
                        terms=[dict(name="Urban planning", count=8), dict(name="Water management", count=6)])

        async with async_playwright() as pw:
            if not Path(pw.chromium.executable_path).is_file():
                self.skipTest("Playwright Chromium is not installed")
            browser = await pw.chromium.launch()
            try:
                page = await browser.new_page(viewport={"width": 1200, "height": 820})
                page.set_default_timeout(5500)
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.route("**/*", intercept)
                await page.goto(base + "/")
                await page.fill("#startTerms", "Cities")
                await page.click('[data-act="learning"]')
                with patch.object(server.zotero_learning, "learn", side_effect=topics):
                    await page.click('[data-act="learnPreview"]')
                    await page.check('input[value="Urban planning"]')
                await page.click('[data-act="learnMerge"]')
                await page.wait_for_selector("#learningPanel", state="detached")
                self.assertEqual(await page.input_value("#startTerms"), "Cities，Urban planning")
                with s.db() as c:
                    self.assertEqual(s.search_phrases(c), [])
                    self.assertEqual(s.learning_state(c)["active"]["watch"], "review")
                async with page.expect_response("**/api/rules") as response:
                    await page.click('#startTopics button[type="submit"]')
                self.assertTrue((await response.value).ok)
                with s.db() as c:
                    self.assertIn("Urban planning", s.search_phrases(c))
                    self.assertIn("openalex", s.collection_sources(c))
                await page.wait_for_timeout(350)
                await page.click('.masthead-nav [data-nav="prefs"]')
                await page.click('[data-act="learning"]')
                await page.check('input[value="Water management"]')
                await page.click('[data-act="learnUse"]')
                await page.wait_for_selector("#learningPanel", state="detached")
                self.assertEqual(await page.input_value("#paperTerms"), "Cities，Urban planning，Water management")
                async with page.expect_response("**/api/rules?**") as reply:
                    await page.click('[data-act="saveRules"]')
                self.assertTrue((await reply.value).ok)
                with s.db() as c:
                    self.assertIn("Water management", s.search_phrases(c))
                await page.locator('#toast:has-text("个人订阅已保存")').wait_for()
                await page.click('.settings-nav [data-act="go:updates"]')
                await page.click('[data-act="checkVersion"]')
                await page.wait_for_selector('#updateRoutes [data-act="mirror"]')
                await page.click('#updateRoutes [data-act="github"]')
                with patch.object(server.app.state, "start_trial", create=True) as start:
                    await page.reload()
                    await page.click('.masthead-nav [data-nav="prefs"]')
                    await page.click('.settings-nav [data-act="go:management"]')
                    async with page.expect_response("**/api/data/trial"):
                        await page.click('[data-act="manage:trial"]')
                    start.assert_called_once()
                    await page.click('[data-act="go:setup"]')
                    self.assertIn("Water management", await page.input_value("#startTerms"))
                    await page.fill("#startTerms", "discard this")
                    await page.click('[data-act="go:management"]')
                    with s.db() as c:
                        self.assertIn("Water management", s.search_phrases(c))
                    await page.click('[data-act="manage:uninstall"]')
                    self.assertFalse(await page.is_checked("#purgeData"))
                    await page.fill("#dataPhrase", "彻底卸载")
                    await page.check("#purgeData")
                    self.assertEqual(await page.input_value("#dataPhrase"), "")
                    self.assertTrue(await page.is_disabled('[data-act="manage:apply"]'))
                    await page.keyboard.press("Escape")
                    await page.click('[data-act="manage:reset"]')
                    await page.fill("#dataPhrase", "恢复默认设置")
                    await page.click('[data-act="manage:apply"]')
                    await page.wait_for_selector("#startTerms")
                    self.assertEqual(await page.input_value("#startTerms"), "")
                self.assertEqual(errors, [])
            finally:
                await browser.close()

    async def test_personal_settings_navigation_and_independent_saves(self):
        """Optional browser test. Route the real frontend to the isolated ASGI app."""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            self.skipTest("Playwright is not installed")
        await self.open_app()
        writes, errors = [], []
        mobile = {"configured": True, "enabled": False, "format": "links"}

        async def intercept(route):
            request = route.request
            base = str(self.api.base_url).rstrip("/")
            if not request.url.startswith(base + "/"):
                errors.append("unexpected external request")
                return await route.abort()
            path = request.url[len(base):]
            if request.method == "POST":
                data = request.post_data_json
                writes.append((path, data))
                if path == "/api/mobile/config":
                    mobile.update({key: value for key, value in data.items() if key != "sendkey"})
                    return await route.fulfill(json=mobile)
                if path == "/api/reading/notes":
                    return await route.fulfill(json={"configured": bool(data["folder"]), **data})
                return await route.abort()
            if path == "/api/reading/settings":
                return await route.fulfill(json={"notes": {"folder": ""}, "mobile": mobile})
            result = await self.api.get(path)
            await route.fulfill(status=result.status_code, body=result.content,
                                content_type=result.headers.get("content-type", ""))

        async with async_playwright() as pw:
            if not Path(pw.chromium.executable_path).is_file():
                self.skipTest("Playwright Chromium is not installed")
            browser = await pw.chromium.launch()
            page = await browser.new_page()
            page.set_default_timeout(5000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.route("**/*", intercept)
            await page.goto(str(self.api.base_url).rstrip("/") + "/")
            await page.click('.masthead-nav [data-nav="prefs"]')
            await page.fill("#paperTerms", "urban heat island")

            async def navigate(name):
                await page.click(f'.settings-nav [data-act="go:{name}"]')
                await page.wait_for_selector(f'.settings-nav [aria-current][data-act="go:{name}"]')

            await navigate("admin")
            await navigate("wechat")
            await page.click('[data-act="wxQuick"]')
            self.assertEqual(await page.locator(".wx-finder").count(), 1)
            await page.keyboard.press("Escape")
            await navigate("push")
            await page.check("#mobileEnabled")
            guides = page.locator("#mobileWechatGuides")
            self.assertFalse(await guides.is_checked())
            self.assertTrue(await guides.is_disabled())
            await page.select_option("#mobileFormat", "deepseek")
            self.assertTrue(await guides.is_disabled())
            await page.check("#mobileWechatPosts")
            self.assertTrue(await guides.is_enabled())
            self.assertFalse(await guides.is_checked())
            for parent in ("#mobileEnabled", "#mobileWechatPosts"):
                await guides.check()
                await page.uncheck(parent)
                self.assertTrue(await guides.is_disabled())
                self.assertFalse(await guides.is_checked())
                await page.check(parent)
            await guides.check()
            await page.select_option("#mobileFormat", "review")
            self.assertTrue(await guides.is_disabled())
            self.assertFalse(await guides.is_checked())
            await page.select_option("#mobileFormat", "deepseek")
            await page.check("#mobileWechatSubscriptions")
            await guides.check()
            self.assertEqual(await page.locator("#notesFolder").count(), 0)
            # Dismiss an unsaved-change prompt. The live form must survive.
            await page.click('.settings-nav [data-act="go:tools"]')
            self.assertTrue(await page.is_checked("#mobileEnabled"))
            # A dismissed consent dialog must not authorize a call or send the new settings.
            await page.click('[data-act="mobileSave"]')
            self.assertEqual(writes, [])
            confirmations = []

            async def accept(dialog):
                confirmations.append(dialog.message)
                await dialog.accept()

            page.on("dialog", accept)
            await page.click('[data-act="mobileSave"]')
            await page.wait_for_selector("#mobileFeedback:text('推送设置已保存')")
            self.assertTrue(await guides.is_checked())
            self.assertEqual(len(confirmations), 1)
            self.assertIn("推文中文导读", confirmations[0])
            self.assertIn("正文节选", confirmations[0])
            await guides.uncheck()
            await page.click('[data-act="mobileToday"]')
            await page.wait_for_selector("#mobileFeedback:text('请先保存推送设置')")
            await guides.check()
            await page.click('[data-act="mobileSave"]')
            await page.wait_for_selector("#mobileFeedback:text('推送设置已保存')")
            self.assertEqual(len(confirmations), 1)
            await navigate("tools")
            await page.fill("#notesFolder", "example")
            self.assertEqual(await page.locator("#mobileKey").count(), 0)
            await page.click('[data-act="readingFolderSave"]')
            await page.wait_for_selector("#notesFeedback:text('已保存')")
            await navigate("models")
            await page.set_viewport_size({"width": 360, "height": 800})
            await navigate("prefs")
            self.assertEqual(await page.input_value("#paperTerms"), "urban heat island")
            self.assertTrue(await page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            self.assertEqual([path for path, _ in writes], ["/api/mobile/config"] * 2 + ["/api/reading/notes"])
            self.assertTrue(writes[0][1]["enabled"])
            self.assertTrue(writes[0][1]["wechatGuides"])
            self.assertTrue(writes[0][1]["wechatSubscriptions"])
            self.assertEqual(writes[2][1], {"folder": "example"})
            self.assertEqual(errors, [])
            await browser.close()

    def legacy_interests(self):
        with s.db() as c:
            c.execute("DELETE FROM switches WHERE code='topic_search'")
            c.executemany("UPDATE switches SET enabled=1 WHERE code=?", [(code,) for code in s.SOURCES])
            rules = s.rules(c, 1)
            rules.pop("search_mode", None)  # Pre-topic profiles never enabled bilingual queries.
            rules["topics"]["paper"]["any"] = ["SiC", "界面热导", "phonon"]
            rules["profile"] = "自定义材料课题"
            s.save_rules(c, 1, rules)
        s.init()

    async def test_library_translation_is_explicit_public_only_and_reusable(self):
        self.legacy_interests()
        with s.db() as c:
            doc = s.put(c, dict(type="paper", title="Phonon transport", doi="10.1234/paper",
                              excerpt="We measured phonon transport.", evidence="论文摘要"), 0, "openalex")
            s.mark_reading(c, 1, doc, "read")
        path = "/api/library/translate"
        request = dict(docs=[doc])
        reply = json.dumps(dict(papers={"1": dict(heading="声子输运", abstract_zh="我们测量了声子输运。")}))
        with (patch("mobile_push.mobile_review._deepseek", return_value=reply) as model,
              patch("mobile_push._post") as send,
              patch.object(server.editor, "trigger_enrich_user")):
            self.assertNotEqual((await self.api.post(path, json=request)).status_code, 200)
            await self.open_app()
            for invalid in ([True], [], [doc, doc], ["1"], list(range(1, 7)), [9999]):
                self.assertNotEqual((await self.api.post(path, json=dict(docs=invalid))).status_code, 200)
            self.assertNotEqual((await self.api.post(path, json=dict(request, title="untrusted"))).status_code, 200)
            initial = (await self.api.get("/api/dashboard")).json()["items"][0]
            self.assertTrue(initial["canTranslateLibrary"])
            model.assert_not_called()
            result = (await self.api.post(path, json=request)).json()
            self.assertFalse(result["remaining"])
            self.assertEqual(result["guides"][str(doc)]["heading"], "声子输运")
            self.assertEqual(result, (await self.api.post(path, json=request)).json())
            s.init()
            item = (await self.api.get("/api/dashboard")).json()["items"][0]
            self.assertEqual(item["title"], "Phonon transport")
            self.assertEqual(item["activity"], initial["activity"])
            self.assertEqual(item["libraryGuide"]["abstract_zh"], "我们测量了声子输运。")
            model.assert_called_once()
            system, payload = model.call_args.args
            self.assertEqual(system, server.mobile_push.mobile_review._PROMPT)
            self.assertEqual(json.loads(payload), {"1": dict(title="Phonon transport",
                                                             abstract="We measured phonon transport.")})
            send.assert_not_called()
        with s.db() as c:
            for table in ("editions", "daily_guides", "mobile_outbox", "mobile_push_history"):
                self.assertFalse(c.execute("SELECT * FROM " + table).fetchall())

    async def test_search_preview_legacy_opt_in_undo_and_bounded_public_terms(self):
        self.legacy_interests()
        await self.open_app()
        with s.db() as c:
            saved = s.rules(c, 1)
            self.assertIsNone(s.search_phrases(c))
        plan = (await self.api.post("/api/query-preview", json={
            "words": ["界面热导", "星系演化"], "bilingual": True, "interests": ["SiC", "界面热导"],
        })).json()
        self.assertIn("thermal boundary conductance", plan["added"])
        self.assertIn("galaxy evolution", plan["added"])
        self.assertNotIn("thermal conductivity", plan["added"])
        self.assertEqual(plan["support"], ["SiC"])
        self.assertIn('all:"galaxy evolution"', plan["queries"]["arxiv"][0])
        draft = dict(saved, search_mode="bilingual", query_terms=["界面热导", "星系演化"])
        self.assertEqual((await self.api.post("/api/rules?preview=true", json=draft)).status_code, 200)
        with s.db() as c:
            self.assertIsNone(s.search_phrases(c))
        self.assertEqual((await self.api.post("/api/rules", json=draft)).status_code, 200)
        with s.db() as c:
            self.assertEqual(s.search_phrases(c), plan["terms"])
            self.assertEqual(s.rules(c, 1)["topics"], saved["topics"])
            self.assertFalse(s.enabled(c, "topic_search"))
            self.assertIn("wxmat", s.collection_sources(c))
        for words in [["http://example.org"], ["a@b.com"], ["X"] * 19]:
            bad = dict(draft, query_terms=words)
            self.assertIn((await self.api.post("/api/rules", json=bad)).status_code, (400, 422))
        self.assertEqual((await self.api.post("/api/rules", json=dict(draft, search_mode="default"))).status_code, 200)
        with s.db() as c:
            self.assertIsNone(s.search_phrases(c))
            self.assertEqual(s.rules(c, 1), saved)

    async def test_vote_can_be_undone_and_does_not_write_paper_feedback(self):
        self.legacy_interests()
        await self.open_app()
        with s.db() as c:
            post = s.put(c, dict(type="clue", topic="paper", title="界面热导案例",
                                 source=s.SOURCES["wxmat"][0], date=s.now().date().isoformat(),
                                 url="https://mp.weixin.qq.com/s/"+"a"*22), 0, "wxmat")
            paper = s.put(c, dict(type="paper", title="Test paper"), 0, "openalex")
        for value in [1, -1, 0]:
            result = await self.api.post(f"/api/wechat/posts/{post}/vote", json={"vote":value})
            self.assertEqual(result.json(), {"vote": value})
            with s.db() as c:
                self.assertEqual(s.require_doc(c, 1, post)["wxVote"], value)
                self.assertEqual(c.execute("SELECT count(*) FROM activities").fetchone()[0], 0)
        result = await self.api.post(f"/api/wechat/posts/{paper}/vote", json={"vote":1})
        self.assertGreaterEqual(result.status_code, 400)

    async def test_only_loopback_link_can_issue_a_session(self):
        self.assertTrue((await self.api.get("/api/mode")).json()["personal"])
        self.assertEqual((await self.api.get("/api/dashboard")).status_code, 401)
        for path in ("/desktop/start", "/desktop/start?token=wrong", "/desktop/start?token=错误"):
            self.assertEqual((await self.api.get(path)).status_code, 403)
        with patch.dict(os.environ, LAB_DESKTOP_TOKEN=""):
            self.assertEqual((await self.api.get("/desktop/start")).status_code, 403)
        path = "/desktop/start?token=offline-launch"
        self.assertEqual((await self.api.get(path, headers={"host": "example.org"})).status_code, 403)
        remote = httpx.ASGITransport(app=server.app, client=("192.0.2.1", 54321))
        async with httpx.AsyncClient(transport=remote, base_url=self.api.base_url) as nonlocal_client:
            self.assertEqual((await nonlocal_client.get(path)).status_code, 403)
        await self.open_app()
        await self.open_app()
        self.assertEqual((await self.api.get("/api/dashboard")).status_code, 200)
        with s.db() as c:
            tokens = c.execute("SELECT purpose,digest FROM tokens").fetchall()
            expected_digest = s.sha(self.api.cookies[server.COOKIE])
            self.assertEqual([tuple(r) for r in tokens], [("session", expected_digest)])
        async with server.lifespan(server.app):
            self.assertEqual((await self.api.get("/api/dashboard")).status_code, 401)

    async def test_fresh_install_preferences_and_offline_favorites(self):
        await self.open_app()
        view = (await self.api.get("/api/dashboard")).json()
        self.assertTrue(view["personalMode"])
        self.assertTrue(view["user"]["admin"])
        self.assertFalse(view["items"] or view["personal"] or view["today"] or view["outbound"])
        rules = view["rules"]
        self.assertEqual(rules["search_mode"], "bilingual")
        self.assertTrue(rules["topics"]["paper"]["preprints"])
        self.assertEqual(rules["topics"]["paper"]["any"], [])
        self.assertEqual(rules["topics"]["paper"]["sources"], [])
        self.assertFalse(rules["profile"] or rules["topics"]["paper"]["clues"])
        self.assertTrue(view["modules"]["topic_search"])
        self.assertFalse(view["wechat"]["builtins"] or view["wechat"]["subscriptions"])
        self.assertFalse(any(view["modules"][code] for code in wxfeeds.BUILTIN))
        self.assertFalse(any(source["kind"] == "wechat" for source in view["sources"]))
        self.assertEqual(
            {v["code"]: v["name"] for v in view["sources"] if v["topic"] == "paper"},
            {"arxiv": "arXiv", "openalex": "OpenAlex"},
        )
        self.assertTrue(view["modules"]["arxiv"] and view["modules"]["openalex"])
        with s.db() as c:
            self.assertEqual(s.collection_sources(c), {})
        self.assertFalse(view["modules"]["ai"] or rules["topics"]["ai"]["enabled"])
        self.assertFalse(view["llm"]["autoDaily"] or rules["smart_curate"])
        rules["topics"]["ai"]["enabled"] = True
        rules["topics"]["paper"]["any"] = ["SiC"]
        self.assertEqual((await self.api.post("/api/rules", json=rules)).status_code, 200)
        item = {"title": "SiC thermal conductivity", "topic": "paper", "excerpt": "待对照原文"}
        doc = (await self.api.post("/api/submit", json=item)).json()["id"]
        self.assertEqual((await self.api.post(f"/api/item/{doc}/save")).status_code, 200)
        s.init()
        view = (await self.api.get("/api/dashboard")).json()
        self.assertEqual(view["rules"]["topics"]["paper"]["any"], ["SiC"])
        self.assertTrue(view["modules"]["ai"])
        self.assertEqual(view["personal"][0]["id"], doc)
        self.assertTrue(view["items"][0]["private"])
        self.assertEqual(view["items"][0]["evidence"], "个人摘录")
        self.assertEqual((await self.api.get("/api/week")).json()["entries"][0]["id"], doc)
        self.assertEqual((await self.api.post(f"/api/item/{doc}/unsave")).status_code, 200)
        self.assertFalse((await self.api.get("/api/week")).json()["entries"])

    async def test_public_account_lookup_and_single_bookmark(self):
        await self.open_app()
        view = (await self.api.get("/api/dashboard")).json()
        names, ids = view["wechat"]["catalog"], wxfeeds.account_ids()
        self.assertEqual(len(ids), len(set(ids.values())))
        self.assertTrue(all(wxfeeds.ID.fullmatch(k) and k in names for k in ids))
        feed = next(k for k in ids if k not in view["wechat"]["builtins"])
        from urllib.parse import quote

        link = "https://mp.weixin.qq.com/s?__biz=" + quote(ids[feed]) + "&mid=2&idx=1&sn=" + "a"*32
        lookup = "/api/wechat/resolve"
        save = "/api/wechat/bookmark"
        response = await self.api.post(lookup, json={"link": "推荐：" + link + "&scene=4。"})
        result = response.json()
        self.assertEqual((result["feed"], result["name"], result["url"]), (feed, names[feed], link))
        self.assertIsNone(result["doc"])
        for bad in (link + " " + link, link.replace(".com/", ".com.evil.test/"),
                    link.replace("mp.", "user@mp."), link.replace(".com/", ".com:8080/"), link[:-2]):
            self.assertEqual((await self.api.post(lookup, json={"link": bad})).status_code, 400)
        doc = (await self.api.post(save, json={"link": link, "title": "单篇收藏"})).json()["id"]
        self.assertEqual((await self.api.post(save, json={"link": link + "&scene=8"})).json()["id"], doc)
        self.assertTrue((await self.api.post(lookup, json={"link": link})).json()["saved"])
        view = (await self.api.get("/api/dashboard")).json()
        self.assertFalse(view["wechat"]["subscriptions"])
        item, = view["items"]
        self.assertTrue(item["private"] and item["libraryMatch"] and item["activity"]["save"])
        self.assertFalse(item["wxMatch"])
        self.assertEqual(item["title"], "单篇收藏")
        with s.db() as c:
            c.execute("UPDATE switches SET enabled=0 WHERE code='favorites'")
        self.assertEqual((await self.api.post(save, json={"link": link})).status_code, 400)

    async def test_short_article_read_only_public_metadata_and_fallback(self):
        await self.open_app()
        link = "https://mp.weixin.qq.com/s/" + "u"*22
        feed, biz = next(iter(wxfeeds.account_ids().items()))
        html = (f'<script>var biz="{biz}"</script><meta property="og:title" content="公开文章">')
        response = Mock(status_code=200)
        response.iter_content.return_value = [html.encode()]
        with patch.object(wechat_articles.requests, "get", return_value=response) as get:
            result = wechat_articles.resolve(link + "?scene=3")
            self.assertEqual((result["feed"], result["title"]), (feed, "公开文章"))
            get.assert_called_once_with(link, allow_redirects=False, timeout=(3, 5), stream=True)
            response.close.assert_called_once()
            response.status_code = 302
            response.headers = {"Location": "https://example.org/check"}
            self.assertFalse(wechat_articles.resolve(link)["feed"])
            self.assertEqual(get.call_count, 2)
        with s.db() as c:
            doc = s.put(c, dict(type="clue", topic="paper", title="原始题名", source="材料人",
                                url=link + "?scene=2"), 0, "wxmat")
        self.assertEqual(wechat_articles.bookmark(link, "不覆盖"), {"id": doc})
        self.assertEqual(wechat_articles.resolve(link)["title"], "原始题名")
        with s.db() as c:
            self.assertFalse(s.visible(c, 1)[doc]["has_private"])

    async def test_auto_catalog_checks_more_sources_without_fetching_feeds(self):
        await self.open_app()
        page, prefix = wx_directory.LISTS[wx_directory.BEST]
        file = "d" * 40 + ".xml"

        def fetch(url, **kwargs):
            if url != page:
                raise OSError("offline")
            return f'<opml><body><outline text="海洋考古" xmlUrl="{prefix}{file}"/></body></opml>'.encode()

        with patch.object(wx_directory.sources, "fetch", side_effect=fetch) as directory, \
                patch.object(public_wechat, "_download") as download:
            reply = await self.api.post("/api/wechat/catalog?auto=true", json={})
            self.assertEqual(reply.status_code, 200)
            found = reply.json()
            key = next(key for key, name in found["catalog"].items() if name == "海洋考古")
            self.assertEqual(found["providers"][key], wx_directory.BEST)
            self.assertNotIn(prefix, reply.text)
            directory.reset_mock()
            self.assertEqual((await self.api.post("/api/wechat/catalog?auto=true", json={})).json(), found)
            directory.assert_not_called()
            await self.api.post("/api/wechat/catalog", json={})
            self.assertIn(page, [entry.args[0] for entry in directory.call_args_list])
            download.assert_not_called()
        with s.db() as c:
            self.assertEqual(wxfeeds.subscriptions(c, 1), [])

    async def test_external_directory_refresh_preserves_unavailable_lists_and_direct_rss(self):
        await self.open_app()
        view = (await self.api.get("/api/dashboard")).json()
        view["rules"]["topics"]["paper"]["any"] = ["界面热导"]
        self.assertEqual((await self.api.post("/api/rules", json=view["rules"])).status_code, 200)
        original = view["wechat"]
        self.assertIn("学术之友", original["catalog"].values())
        self.assertIn("计算材料学", original["catalog"].values())
        self.assertIn(wx_directory.XLAB, original["providers"].values())

        def page(url, **kwargs):
            if url == wx_directory.LISTS[wx_directory.PEI][0]:
                return ("<li>微信公众号-公开热学: https://decemberpei.cyou/rssbox/research.xml</li>"
                        "<li>微信公众号-伪造: https://example.org/research.xml</li>").encode()
            raise OSError("offline")

        with patch.object(wx_directory.sources, "fetch", side_effect=page):
            refresh = await self.api.post("/api/wechat/catalog", json={})
        self.assertEqual(set(refresh.json()["failed"]), {"Wechat-Scholar", wx_directory.XLAB, wx_directory.BEST})
        with patch.object(wx_directory.sources, "fetch") as fetch:
            repeat = await self.api.post("/api/wechat/catalog?auto=true", json={})
            fetch.assert_not_called()
        self.assertEqual(refresh.json(), repeat.json())
        self.assertIn("公开热学", repeat.json()["catalog"].values())
        current = (await self.api.get("/api/dashboard")).json()["wechat"]
        self.assertIn(wx_directory.XLAB, current["providers"].values())
        self.assertNotIn("伪造", current["catalog"].values())
        feed = next(key for key, value in current["catalog"].items() if value == "公开热学")
        rss = ("<rss><channel><title>公开热学</title><item><title>界面热导</title>"
               "<link>https://mp.weixin.qq.com/s/" + "h"*22 + "</link></item></channel></rss>")
        with patch.object(public_wechat, "_download", return_value=rss.encode()) as fetch:
            result = await self.api.post("/api/wechat/follow", json=dict(feed=feed, topic="paper"))
            self.assertEqual(result.json()["matched"], 1)
            fetch.assert_called_once_with("https://decemberpei.cyou/rssbox/research.xml")
        extra = rss.replace("公开热学", "目录外热学").replace("h"*22, "z"*22)
        with patch.object(public_wechat, "_download", return_value=extra.encode()):
            result = await self.api.post("/api/wechat/rss", json={"url": "https://feeds.example.org/test.xml"})
            self.assertEqual(result.json()["matched"], 1)
        with s.db() as c:
            self.assertEqual(len(wxfeeds.subscriptions(c, 1)), 2)
            self.assertEqual(len(s.visible(c, 0)), 0)

    async def test_legacy_accounts_keep_saved_interests_and_builtin_sources(self):
        self.legacy_interests()
        await self.open_app()
        view = (await self.api.get("/api/dashboard")).json()
        self.assertNotIn("topic_search", view["modules"])
        self.assertEqual(view["rules"]["topics"]["paper"]["any"], ["SiC", "界面热导", "phonon"])
        self.assertEqual(view["rules"]["profile"], "自定义材料课题")
        built = "gh_41c13c76eca8.xml"
        self.assertTrue(view["wechat"]["builtins"][built]["active"])
        response = await self.api.post("/api/wechat/follow", json=dict(feed=built, topic="paper"))
        self.assertEqual(response.status_code, 400)
        self.assertIn("已内置", response.json()["detail"])

    async def test_personal_account_filters_at_sync_and_rechecks_changes(self):
        await self.open_app()
        view = (await self.api.get("/api/dashboard")).json()
        follow = "/api/wechat/follow"
        feed = "gh_41c13c76eca8.xml"
        self.assertEqual(view["wechat"]["catalog"][feed], "材料人")
        self.assertNotIn(feed, view["wechat"]["builtins"])
        prefs = view["rules"]
        topic = prefs["topics"]["paper"]
        topic.update(any=["界面热导"], exclude=["综述"], must=["SiC"])
        await self.api.post("/api/rules", json=prefs)
        titles = ["SiC 热边界热导", "SiC 界面热导综述", "界面热导", "无关", "SiC 界面热导会议通知",
                  "【招聘】SiC 界面热导", "SiC 界面热导培训班", "SiC 界面热导限时优惠"]
        rows = [dict(type="clue", title=t, url=f"https://mp.weixin.qq.com/s/{i:022d}",
                     date=self.at.date().isoformat(), summary="SiC 界面热导") for i, t in enumerate(titles)]
        payload = dict(feed=feed, topic="paper")
        with patch.object(wxfeeds, "fetch_feed", side_effect=OSError("offline")):
            self.assertEqual((await self.api.post(follow, json=payload)).status_code, 400)
            with s.db() as c:
                self.assertEqual(wxfeeds.subscriptions(c, 1), [])
        with patch.object(wxfeeds, "fetch_feed", return_value=rows) as fetch:
            result = (await self.api.post(follow, json=payload)).json()
            self.assertEqual((result["count"], result["matched"]), (len(rows), 1))
            self.assertEqual((await self.api.post(follow, json=payload)).status_code, 400)
            fetch.assert_called_once()
        items = (await self.api.get("/api/dashboard")).json()["items"]
        self.assertEqual([x["title"] for x in items if x["libraryMatch"]], titles[:1])
        doc, = [x for x in items if x["wxMatch"]]
        self.assertIn("界面热导", doc["wxReason"])
        await self.api.post(f"/api/wechat/mark/{doc['id']}?hide=1")
        self.assertFalse(any(x["wxMatch"] for x in (await self.api.get("/api/dashboard")).json()["items"]))
        await self.api.post(f"/api/wechat/mark/{doc['id']}?hide=0")
        topic.update(any=[], must=[])
        await self.api.post("/api/rules", json=prefs)
        self.assertFalse(any(x["wxMatch"] for x in (await self.api.get("/api/dashboard")).json()["items"]))

    async def test_library_keeps_user_choices_without_daily_quota_or_unrelated_feeds(self):
        await self.open_app()
        with s.db() as c:
            project = server.research_projects.save(c, None, "项目", ["SiC"])
            prefs = s.rules(c, 1)
            prefs["topics"]["paper"].update(any=["SiC", "界面热导"], limit=1)
            s.save_rules(c, 1, prefs)
            for i, title in enumerate(["无关论文", "SiC 研究", "SiC 热边界热导", "手动收录", "读过",
                                       "收藏", "想读", "SiC 不感兴趣", "手动分组", "RIS 导入"]):
                source = {3: "manual:1", 9: "ris"}.get(i, "npj")
                obj = dict(type="paper", title=title, date=self.at.date().isoformat(), journal="SiC")
                doc = s.put(c, obj, int(i in (3, 9)), source)
                if action := {4: "read", 5: "save", 6: "want", 7: "dismiss"}.get(i):
                    c.execute("INSERT INTO activities VALUES(?,?,?,?)", (1, doc, action, s.stamp()))
                if i == 8:
                    c.execute("INSERT INTO paper_projects(doc,project) VALUES(?,?)", (doc, project))
        view = (await self.api.get("/api/dashboard")).json()
        self.assertEqual(len(view["items"]), 10)
        self.assertEqual({x["title"] for x in view["items"] if not x["libraryMatch"]}, {"无关论文", "SiC 不感兴趣"})
        first = next(x for x in view["items"] if x.get("libraryRank") == 0)
        self.assertEqual(first["title"], "SiC 热边界热导")
        self.assertIn("界面热导", first["libraryReason"])

    async def test_team_and_external_features_are_blocked_for_personal_admin(self):
        await self.open_app()
        item = {"title": "SiC", "topic": "paper", "public": True}
        requests = {
            "/api/login": {"demo": 1}, "/api/submit": item, "/api/item/1/share": {},
            "/api/admin/invite": {"name": "Other"}, "/api/admin/remove/2": {},
            "/api/rules?group=true": s.default_rules(), "/api/analysis?group=true": {},
            "/api/admin/connect": {}, "/api/admin/pair-group": {}, "/api/admin/detach-group": {},
            "/api/admin/wecom/test-group-brief": {}, "/api/bind": {}, "/api/unbind": {},
            "/api/admin/switch/delivery?on=true": {}, "/api/admin/switch/bot?on=true": {},
            "/api/admin/switch/summary?on=true": {}, "/api/wechrss/login/start": {},
            "/api/wechrss/login/cancel": {}, "/api/wechrss/logout": {},
        }
        for path, payload in requests.items():
            with self.subTest(path=path):
                self.assertEqual((await self.api.post(path, json=payload)).status_code, 403)
        with s.db() as c:
            self.assertEqual(c.execute("SELECT mode FROM settings_lab").fetchone()[0], "personal")
            self.assertEqual(c.execute("SELECT count(*) FROM users").fetchone()[0], 1)
            self.assertFalse(c.execute("SELECT 1 FROM evidence").fetchone())
        self.assertEqual((await self.api.post("/api/admin/switch/prl?on=true")).status_code, 403)
        self.assertEqual((await self.api.post("/api/admin/switch/openalex?on=false")).status_code, 200)

    async def test_ablesci_checkin_resets_at_beijing_midnight(self):
        await self.open_app()
        path = "/api/ablesci/checkin"
        before = dt.datetime(2026, 12, 25, 15, 59, 59, tzinfo=dt.timezone.utc).astimezone(s.CN)
        mark = {"date": "2026-12-25", "checked": True}
        with patch("labbrief.store.now", return_value=before) as clock:
            self.assertFalse((await self.api.get("/api/ablesci")).json()["checked"])
            for checked in (True, True, False, True):
                result = await self.api.post(path, json={**mark, "checked": checked})
                self.assertIs(result.json()["checked"], checked)
            clock.return_value = before + dt.timedelta(seconds=1)
            self.assertEqual((await self.api.post(path, json=mark)).status_code, 400)
            view = (await self.api.get("/api/dashboard")).json()["ablesci"]
            self.assertEqual(view, {"today": "2026-12-26", "checked": False, "items": []})

    @patch("socket.socket.connect", side_effect=AssertionError("no external connections"))
    async def test_ablesci_local_request_survives_restart_without_reposting(self, connect):
        await self.open_app()
        item = {"topic": "paper", "title": "SiC interfaces", "doi": "10.1234/test"}
        doc = (await self.api.post("/api/submit", json=item)).json()["id"]
        path = f"/api/ablesci/request/{doc}"
        for state in ("pending", "pending", "posted"):
            response = await self.api.post(path, json={"state": state})
            rows = response.json()["items"]
            self.assertEqual([(r["doc"], r["state"]) for r in rows], [(doc, state)])
        async with server.lifespan(server.app):
            await self.open_app()
            self.assertEqual((await self.api.get("/api/ablesci")).json()["items"], rows)
            received = await self.api.post(path, json={"state": "received"})
            self.assertEqual(received.json()["items"][0]["state"], "received")
            self.assertFalse((await self.api.post(path, json={"state": "remove"})).json()["items"])
            self.assertEqual((await self.api.get("/api/dashboard")).json()["items"][0]["id"], doc)
        connect.assert_not_called()

    async def test_ablesci_requires_personal_session_visible_paper_and_valid_state(self):
        path = "/api/ablesci"
        self.assertEqual((await self.api.get(path)).status_code, 401)
        await self.open_app()
        mark = {"date": s.now().date().isoformat(), "checked": True}
        with patch.object(s, "PERSONAL", False):
            self.assertEqual((await self.api.get(path)).status_code, 403)
            self.assertEqual((await self.api.post(path + "/checkin", json=mark)).status_code, 403)
        with s.db() as c:
            clue = s.put(c, dict(type="clue", topic="paper", title="新闻线索"), 1, "manual:1")
            private = s.put(c, dict(type="paper", title="Other owner"), 2, "ris")
        for doc in (clue, private):
            response = await self.api.post(f"{path}/request/{doc}", json={"state": "pending"})
            self.assertEqual(response.status_code, 400)
        invalid = await self.api.post(f"{path}/request/{clue}", json={"state": "unknown"})
        self.assertEqual(invalid.status_code, 422)
        self.assertFalse((await self.api.get(path)).json()["items"])

    async def test_manual_sync_after_missed_empty_edition(self):
        await self.open_app()
        late = self.at + dt.timedelta(hours=2)
        with patch("labbrief.notifications.delivery.refresh", new_callable=AsyncMock) as refresh:
            await delivery.resume_demo(late)
            refresh.assert_not_called()
        view = (await self.api.get("/api/dashboard")).json()
        self.assertIsNone(view["today"])
        view["rules"]["topics"]["paper"]["any"] = ["urban mobility"]
        self.assertEqual((await self.api.post("/api/rules", json=view["rules"])).status_code, 200)
        paper = {"title": "Urban mobility and bicycle commuting", "type": "paper", "source": "OpenAlex"}
        with (patch("labbrief.recommendations.editor.read_source", return_value=[paper]) as fetch,
              patch("labbrief.store.now", return_value=late)):
            response = await self.api.post("/api/admin/refresh?code=openalex")
        self.assertEqual(response.status_code, 200)
        fetch.assert_called_once_with("openalex", terms=["urban mobility"])
        view = (await self.api.get("/api/dashboard")).json()
        self.assertEqual(view["today"]["entries"][0]["title"], paper["title"])
        self.assertEqual(view["today"]["mode"], "catchup")
        self.assertFalse(view["groupEditions"] or view["group"])

    async def test_legacy_later_scheduled_sync_fills_missing_morning_report(self):
        self.legacy_interests()
        late = self.at + dt.timedelta(hours=1)
        paper = {"type": "paper", "title": "Phonon transport in silicon carbide"}
        with (
            patch("labbrief.recommendations.editor.read_source", return_value=[paper]) as fetch,
            patch("labbrief.store.now", return_value=late),
        ):
            await delivery.refresh()
        self.assertEqual(
            {call.args[0] for call in fetch.call_args_list},
            {code for code, source in s.SOURCES.items() if source[1] == "paper"},
        )
        self.assertTrue(all(not call.kwargs for call in fetch.call_args_list))
        with s.db() as c:
            rows = c.execute("SELECT uid,mode FROM editions").fetchall()
            self.assertEqual([tuple(r) for r in rows], [(1, "catchup")])

    async def test_scheduled_digest_is_private_even_with_outbound_environment(self):
        with s.db() as c:
            s.put(c, {"type": "paper", "title": "SiC interfaces"}, 1, "manual:1")
            c.execute("UPDATE switches SET enabled=1 WHERE code='delivery'")
        transport = AsyncMock()
        with patch.dict(os.environ, LAB_SEND="1", LAB_BOT="1", LAB_SEND_GROUP="1"):
            await delivery.tick(self.at, transport)
            await delivery.tick(self.at, transport)
        transport.assert_not_called()
        with s.db() as c:
            rows = c.execute("SELECT uid,state FROM deliveries").fetchall()
            self.assertEqual([tuple(r) for r in rows], [(1, "preview")])

    async def test_api_key_and_private_snippets_never_trigger_unrequested_calls(self):
        await self.open_app()
        cfg = {"provider": "ollama", "model": "local"}
        with patch("labbrief.recommendations.editor.trigger_enrich_user") as trigger:
            self.assertFalse((await self.api.post("/api/llm/config", json=cfg)).json()["autoDaily"])
            with s.db() as c:
                snippet = dict(
                    type="paper", title="SiC interfaces", url="https://example.org",
                    excerpt="A search snippet", evidence="联网检索",
                )
                s.put(c, snippet, 1, "websearch")
            self.assertEqual((await self.api.get("/api/dashboard")).status_code, 200)
            trigger.assert_not_called()
