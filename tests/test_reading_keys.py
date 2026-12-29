"""Exercise the desktop reading flow without a user profile or any network I/O."""

import unittest
from pathlib import Path


class ReadingKeyTests(unittest.TestCase):
    def test_reader_navigation_and_marking(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("Playwright is not installed")

        static = Path(__file__).resolve().parents[1] / "static"
        papers = [dict(id=n, code=f"R{n:04}", title=f"Example {n}", journal="Demo",
                       excerpt="Abstract. " * 40, tags=[], links=[], origins=[], activity={}, topic="paper",
                       type="paper", libraryMatch=True, libraryRank=n, date="2026-01-01")
                  for n in range(1, 18)]
        papers[1].update(type="clue", wx=True)
        dashboard = dict(items=papers, personal=papers[:4], user={"admin": True},
                         modules={"paper": True, "favorites": True}, projects=[],
                         time="2026-01-01T08:00:00", rules={}, rejected={})
        writes, errors = [], []
        base = "http://127.0.0.1:18488"

        def serve(route):
            path = route.request.url.removeprefix(base)
            if path == "/":
                return route.fulfill(path=static / "index.html")
            if path.startswith("/assets/"):
                return route.fulfill(path=static / path.removeprefix("/assets/"))
            if path == "/api/mode":
                return route.fulfill(json={"personal": True})
            if path == "/api/dashboard":
                return route.fulfill(json=dashboard)
            if path == "/api/reading/check":
                return route.fulfill(json={"items": {}})
            if path.startswith("/api/item/"):
                doc, verb = path.split("/")[-2:]
                writes.append((int(doc), verb))
                state = papers[int(doc) - 1]["activity"]
                if verb in ("read", "want", "unmark"):
                    state.pop("read", None)
                    state.pop("want", None)
                if verb == "unsave":
                    state.pop("save", None)
                elif verb != "unmark":
                    state[verb] = "2026-01-01"
                return route.fulfill(json={})
            errors.append(path)
            route.abort()

        with sync_playwright() as pw:
            if not Path(pw.chromium.executable_path).is_file():
                self.skipTest("Playwright Chromium is not installed")
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": 960, "height": 640})
            page.set_default_timeout(5000)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("**/*", serve)
            page.goto(base)
            page.wait_for_selector(".mag-title-btn")
            press = page.keyboard.press

            def focus(selector, doc):
                page.wait_for_selector(f'{selector}[data-act="detail:{doc}"]:focus')
                self.assertTrue(page.evaluate("""() => {
                    const box = document.activeElement.getBoundingClientRect();
                    return box.top >= document.querySelector(".masthead").getBoundingClientRect().bottom
                      && box.bottom < innerHeight && getComputedStyle(document.activeElement).outlineStyle !== "none";
                }"""))

            press("1")  # no selected paper
            press("j")
            focus(".mag-title-btn", 1)
            press("j")
            focus(".mag-title-btn", 3)
            press("1")
            page.wait_for_selector('#page [data-act="save:3"][aria-pressed="true"]')
            focus(".mag-title-btn", 3)
            press("Enter")
            page.wait_for_selector('#modal[open] #readingStatus[data-doc="3"]')
            press("2")
            page.wait_for_selector('#modal [data-act="want:3"][aria-pressed="true"]')
            press("3")
            page.wait_for_selector('#modal [data-act="read:3"][aria-pressed="true"]')
            press("Escape")
            focus(".mag-title-btn", 3)
            press("k")
            focus(".mag-title-btn", 1)

            page.click('.masthead-nav [data-nav="library"]')
            page.wait_for_selector(".library-page")
            press("j")
            press("j")
            focus(".entry-title-btn", 3)  # skip non-paper items
            for extra in ({"repeat": True}, {"isComposing": True}, {"altKey": True}):
                page.dispatch_event(".entry-title-btn:focus", "keydown", {"key": "1", **extra})
            press("1")
            page.wait_for_selector('#page [data-act="save:3"][aria-pressed="false"]')
            focus(".entry-title-btn", 3)
            page.focus('[data-act="detail:15"]')
            press("j")
            focus(".entry-title-btn", 16)
            click_read = '[data-act="readingTab:read"]'
            page.click(click_read)
            press("j")
            focus(".entry-title-btn", 3)
            press("3")
            page.wait_for_selector(click_read + ":focus")
            self.assertEqual(page.locator("[data-library-doc]").count(), 0)
            press("Control+k")
            page.keyboard.type("jk123")
            self.assertEqual(page.input_value("#search"), "jk123")
            papers[0].update(rating=4, activity={"read": "2026-01-01"})
            page.click('.masthead-nav [data-nav="home"]')
            page.wait_for_selector(".mag-title-btn")
            page.click(".date-trigger")
            press("j")
            self.assertFalse(page.locator(".mag-title-btn:focus").count())
            press("Escape")
            page.focus('[data-act="detail:1"]')
            confirmations = []

            def decline(prompt):
                confirmations.append(prompt.message)
                prompt.dismiss()

            page.on("dialog", decline)
            press("2")
            self.assertEqual(len(confirmations), 1)
            self.assertIn("4 星评价", confirmations[0])
            self.assertEqual(writes, [(3, "save"), (3, "want"), (3, "read"), (3, "unsave"), (3, "unmark")])
            self.assertEqual(errors, [])
            browser.close()
