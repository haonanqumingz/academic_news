"""Exercise the personal WeChat finder in an isolated browser without fetching feeds."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import server
from labbrief import store as s
from labbrief.feeds import wx_directory


class WechatFinderTests(unittest.IsolatedAsyncioTestCase):
    async def test_finder_entry_points_modes_and_article_validation(self):
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            self.skipTest("Playwright is not installed")

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        names = {"cities": "城市生态研究", "sleep": "睡眠研究", "chip-test-index": "行家说三代半",
                 "chip-wafer-index": "学晶圆", "simulation": "半导体先进技术与仿真"}
        for ctx in (
            patch.dict(os.environ, LAB_MODE="personal", LAB_HOME=str(home), LAB_DESKTOP_TOKEN="offline",
                       LAB_JOBS="0", LAB_WEB_CATCHUP="0", LAB_SEND="0", LAB_BOT="0"),
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True),
            patch.object(wx_directory, "directory", return_value=(names, {}, {})),
            patch("labbrief.llm.load_config", return_value=None),
            patch("requests.sessions.Session.send", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        base = "http://127.0.0.1:18780"
        api = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url=base,
                                headers={"X-Lab": "1"})
        self.addAsyncCleanup(api.aclose)
        self.assertEqual((await api.get("/desktop/start?token=offline")).status_code, 303)
        rss = "https://feeds.example.org/ecology.xml"
        article = "https://mp.weixin.qq.com/s/UnlistedPaper"
        invalid = "https://mp.weixin.qq.com/s/RejectedLink"
        writes, errors = [], []
        new_catalog = {**names, "rss-new": "CO2&Ocean"}

        async def intercept(route):
            request = route.request
            if not request.url.startswith(base + "/"):
                errors.append("external request")
                return await route.abort()
            path = request.url[len(base):]
            if request.method == "GET":
                reply = await api.get(path)
                return await route.fulfill(status=reply.status_code, body=reply.content,
                                           content_type=reply.headers.get("content-type", ""))
            data = request.post_data_json
            writes.append((path, data))
            if path == "/api/wechat/catalog?auto=true":
                partial = len([url for url, _ in writes if url == path]) > 1
                return await route.fulfill(json={"catalog": new_catalog, "providers": {"rss-new": "BestBlogs"},
                                                 "failed": ["BestBlogs"] if partial else []})
            if path == "/api/wechat/catalog":
                return await route.fulfill(json={"catalog": {**new_catalog, "ocean": "海洋生态"},
                                                 "providers": {}, "failed": []})
            if path == "/api/wechat/resolve":
                if data["link"] == invalid:
                    return await route.fulfill(status=400, json={"detail": "链接校验失败"})
                return await route.fulfill(json={"url": article, "title": "森林与城市", "feed": "",
                                                 "name": "", "saved": False, "doc": None})
            if path == "/api/wechat/bookmark":
                return await route.fulfill(json={"id": 1})
            if path == "/api/wechat/follow":
                return await route.fulfill(json={"count": 1, "matched": 1})
            if path == "/api/wechat/rss":
                return await route.fulfill(json={"name": "生态期刊", "feed": "rss-eco", "count": 2})
            errors.append(path)
            return await route.abort()

        async with async_playwright() as pw:
            if not Path(pw.chromium.executable_path).is_file():
                self.skipTest("Playwright Chromium is not installed")
            browser = await pw.chromium.launch()
            try:
                page = await browser.new_page(viewport={"width": 1160, "height": 810})
                page.set_default_timeout(5000)
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.route("**/*", intercept)
                await page.goto(base + "/")
                await page.wait_for_selector('.masthead [data-act="submit"]')
                self.assertEqual(await page.locator('.masthead [data-act="wxQuick"]').count(), 0)
                await page.click('.masthead [data-act="submit"]')
                await page.click('#modal [data-act="wxQuick"]')
                panel = page.locator(".wx-finder")
                field = panel.locator(".wx-query")

                async def mode(name):
                    await panel.locator(f'[data-wx-mode="{name}"][aria-pressed="true"]').wait_for()

                async def paste(text):
                    # Emulate pasted input without reading or replacing the system clipboard.
                    await field.evaluate("""(field, text) => {
                        field.value = text;
                        field.dispatchEvent(new InputEvent('input', {
                            bubbles: true, inputType: 'insertFromPaste', data: text
                        }));
                    }""", text)

                await mode("name")
                await field.fill("芯片器件")
                await panel.locator('[data-wx-follow="simulation"]').wait_for()
                self.assertEqual(await panel.locator("[data-wx-follow]").count(), 3)
                await field.fill("SiC")
                await panel.locator('[data-wx-follow="chip-test-index"]').wait_for()
                self.assertEqual(await panel.locator("[data-wx-follow]").count(), 1)
                await panel.get_by_text("芯知精选只收录", exact=False).wait_for()
                await field.fill("短暂的未匹配输入")
                await field.fill("城市生态")
                await panel.locator('[data-wx-follow="cities"]').wait_for()
                self.assertEqual(await panel.locator("[data-wx-follow]").count(), 1)
                self.assertFalse(writes)
                async with page.expect_response(base + "/api/dashboard"):
                    await panel.locator('[data-wx-follow="cities"]').click()
                await field.fill("CO2与Ocean")
                await panel.get_by_text("正在查找更多公开来源…").wait_for()
                await panel.locator('[data-wx-follow="rss-new"]').wait_for()
                await panel.get_by_text("BestBlogs").wait_for()
                candidate = panel.locator('[data-wx-follow="rss-new"]')
                await candidate.hover()
                # The light hover background requires the same dark text as the resting button.
                self.assertTrue(await candidate.evaluate("""el => {
                    const sample = document.createElement('span');
                    sample.style.color = 'var(--accent)';
                    el.append(sample);
                    const matches = getComputedStyle(el).color === getComputedStyle(sample).color;
                    sample.remove();
                    return matches;
                }"""))
                self.assertEqual(writes[-1], ("/api/wechat/catalog?auto=true", {}))
                await field.fill("未收录的名字")
                await panel.get_by_text("暂未找到这个号", exact=False).wait_for()
                await panel.locator("[data-wx-follow]").wait_for(state="detached")
                await panel.locator('[data-wx-switch="rss"]').click()
                await mode("rss")
                await panel.locator('[data-wx-mode="name"]').click()
                await paste(rss)
                await mode("rss")
                await panel.locator("[data-wx-rss]").wait_for()
                self.assertEqual(len(writes), 2)
                async with page.expect_response(base + "/api/dashboard"):
                    await panel.locator("[data-wx-rss]").click()
                await page.keyboard.press("Escape")
                await page.click('.masthead-nav [data-nav="prefs"]')
                await page.click('.settings-nav [data-act="go:wechat"]')
                await page.click('#page [data-act="wxQuick"]')
                await mode("name")
                await page.set_viewport_size({"width": 360, "height": 780})
                await field.fill("海洋生态")
                await panel.get_by_text("暂时不可用", exact=False).wait_for()
                await panel.locator("[data-wx-refresh]").click()
                await panel.locator('[data-wx-follow="ocean"]').wait_for()
                await paste(invalid)
                await mode("article")
                await panel.get_by_text("链接校验失败", exact=False).wait_for()
                self.assertEqual(await panel.locator("[data-wx-bookmark]").count(), 0)
                await panel.locator('[data-wx-switch="rss"]').wait_for()
                await panel.locator('[data-wx-switch="name"]').click()
                await paste(article)
                await mode("article")
                await panel.locator("[data-wx-bookmark]").wait_for()
                self.assertTrue(await page.evaluate("""() => [document.documentElement,
                    document.querySelector('#modal'), document.querySelector('.wx-finder')]
                    .every(el => el.scrollWidth <= el.clientWidth)"""))
                async with page.expect_response(base + "/api/dashboard"):
                    await panel.locator("[data-wx-bookmark]").click()
                self.assertEqual(writes, [
                    ("/api/wechat/follow", {"feed": "cities", "topic": "paper"}),
                    ("/api/wechat/catalog?auto=true", {}),
                    ("/api/wechat/rss", {"url": rss}),
                    ("/api/wechat/catalog?auto=true", {}),
                    ("/api/wechat/catalog", {}),
                    ("/api/wechat/resolve", {"link": invalid}),
                    ("/api/wechat/resolve", {"link": article}),
                    ("/api/wechat/bookmark", {"link": article, "title": "森林与城市"}),
                ])
                await page.unroute_all(behavior="wait")
                self.assertEqual(errors, [])
            finally:
                await browser.close()
