"""Exercise personal WeRead settings with a fake shelf and no live requests."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import server
from labbrief import store as s


class WereadUiTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_cancel_import_logout(self):
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            self.skipTest("Playwright is not installed")

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for ctx in (
            patch.dict(os.environ, LAB_MODE="personal", LAB_HOME=str(home), LAB_DESKTOP_TOKEN="offline",
                       LAB_JOBS="0", LAB_WEB_CATCHUP="0", LAB_SEND="0", LAB_BOT="0"),
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True),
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
        writes, errors, saved = [], [], []
        state = "disconnected"
        accounts = [{"name": "城市与生态", "id": "MP_WXS_123"}, {"name": "<b>海洋</b>", "id": "MP_WXS_456"}]

        async def intercept(route):
            nonlocal state
            request = route.request
            if not request.url.startswith(base + "/"):
                errors.append("unexpected external request")
                return await route.abort()
            path = request.url[len(base):]
            if request.method == "POST":
                writes.append((path, request.post_data_json))
            if path.startswith("/api/weread/"):
                action = path.split("/")[-1]
                if action == "login":
                    state = "connecting"
                elif action in ("cancel", "logout"):
                    state = "disconnected"
                elif action == "shelf":
                    if state == "expired":
                        return await route.fulfill(status=400, json={"detail": "微信读书登录已过期"})
                    return await route.fulfill(json={"accounts": accounts})
                elif action == "subscribe":
                    saved.append({"name": accounts[0]["name"], "feed": "wr-123", "topic": "paper"})
                    return await route.fulfill(json={"count": 3, "matched": 1})
                return await route.fulfill(json={"state": state, "available": True, "message": "",
                                                 "connected": state == "connected"})
            if request.method != "GET":
                errors.append(path)
                return await route.abort()
            reply = await api.get(path)
            if path == "/api/dashboard":
                data = reply.json()
                data["wechat"]["subscriptions"] = saved
                return await route.fulfill(json=data)
            await route.fulfill(status=reply.status_code, body=reply.content,
                                content_type=reply.headers.get("content-type", ""))

        async with async_playwright() as pw:
            if not Path(pw.chromium.executable_path).is_file():
                self.skipTest("Playwright Chromium is not installed")
            browser = await pw.chromium.launch()
            try:
                page = await browser.new_page(viewport={"width": 1160, "height": 810})
                page.set_default_timeout(5500)
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.route("**/*", intercept)
                await page.goto(base + "/#wechat")
                await page.click('[data-wr="login"]')
                await page.click('[data-wr="cancel"]')
                await page.click('[data-wr="login"]')
                await page.wait_for_selector('[data-wr="cancel"]')
                state = "connected"
                shelf = page.locator(".wr-shelf")
                await shelf.locator("[data-wr-follow='MP_WXS_456']").wait_for()
                self.assertEqual(await shelf.locator("b").count(), 0)
                await page.set_viewport_size({"width": 360, "height": 780})
                await shelf.get_by_role("searchbox").fill("城市")
                self.assertEqual(await shelf.locator("[data-wr-follow]").count(), 1)
                await shelf.get_by_role("button", name="订阅城市与生态").click()
                await shelf.get_by_text("已订阅", exact=True).wait_for()
                self.assertIn("符合兴趣 1 篇", await shelf.locator(".wx-notice").inner_text())
                self.assertTrue(await page.evaluate("""() => [document.documentElement,
                    document.querySelector('#modal'), document.querySelector('.wr-shelf')]
                    .every(el => el.scrollWidth <= el.clientWidth)"""))
                await page.keyboard.press("Escape")
                await page.locator(".wx-subscriptions .tag", has_text="微信读书").wait_for()
                state = "expired"
                await page.click('[data-wr="shelf"]')
                await shelf.get_by_text("微信读书登录已过期").wait_for()
                await page.keyboard.press("Escape")
                await page.get_by_role("button", name="重新扫码").wait_for()
                page.on("dialog", lambda dialog: dialog.accept())
                await page.click('[data-wr="logout"]')
                await page.wait_for_selector('[data-wr="login"]')
                self.assertEqual(await page.locator('[data-act="wxSync:wr-123"]').count(), 1)
                self.assertEqual(writes, [
                    ("/api/weread/login", {}), ("/api/weread/cancel", {}), ("/api/weread/login", {}),
                    ("/api/weread/shelf", {}), ("/api/weread/subscribe", {"id": "MP_WXS_123"}),
                    ("/api/weread/shelf", {}), ("/api/weread/logout", {}),
                ])
                self.assertEqual(errors, [])
            finally:
                await browser.close()
