"""Offline integration checks for the personal reading report and its date boundaries."""

import datetime as dt
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import httpx

import server
from labbrief import editions, store as s


URL = "/api/reading/insights"
NOW = dt.datetime(2026, 3, 2, 12, tzinfo=s.CN)
METRICS = ("all", "saved", "wanted", "read", "rated", "high", "low", "dismissed", "untouched")


def ago(days):
    return NOW - dt.timedelta(days=days)


def day(days):
    return ago(days).date().isoformat()


def issue(c, created, ids, *, period=None, uid=1, kind="daily"):
    docs = s.visible(c, uid)
    with patch.object(s, "now", return_value=created):
        editions.record(c, uid, kind, period or created, [docs[i] for i in ids], "web")


class Insights(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        home = Path(enter(tempfile.TemporaryDirectory()))
        enter(patch.dict(os.environ, LAB_DESKTOP_TOKEN="example", LAB_MODEL=""))
        enter(patch.multiple(s, PERSONAL=True, DEMO=False, DATA=home, DB=home / "personal.sqlite3"))
        enter(patch.object(server, "COOKIE", "lab_personal"))
        enter(patch("labbrief.llm.load_config", return_value=None))
        self.send = enter(patch("requests.sessions.Session.send", side_effect=AssertionError("offline")))
        self.connect = enter(patch("socket.create_connection", side_effect=AssertionError("offline")))
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://127.0.0.1:18488", headers={"X-Lab": "1"})
        self.addAsyncCleanup(self.api.aclose)
        s.init()
        await self.api.get("/desktop/start?token=example")
        # Session expiry uses wall time. Freeze only the reporting period after login.
        enter(patch.object(s, "now", return_value=NOW))

    async def report(self, days=None):
        # Observe commits made by other connections, including writes to SQLite WAL.
        with s.db() as observer:
            before = observer.execute("PRAGMA data_version").fetchone()[0]
            res = await self.api.get(URL, params={} if days is None else {"days": days})
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(observer.execute("PRAGMA data_version").fetchone()[0], before)
        self.send.assert_not_called()
        self.connect.assert_not_called()
        return res.json()

    def check_group(self, group, **expected):
        for key in METRICS:
            self.assertCountEqual(group[key], expected.get(key, []), key)

    async def test_empty_profile_windows_and_complete_weeks(self):
        for requested in (None, 7, 28, 84):
            with self.subTest(days=requested):
                days = requested or 28
                data = await self.report(requested)
                self.assertEqual(data["days"], days)
                self.assertEqual((data["start"], data["end"]), (day(days - 1), day(0)))
                self.assertEqual((data["previousStart"], data["previousEnd"]), (day(2 * days - 1), day(days)))
                for key in ("positive", "negative", "neutral", "topics", "rising", "avoided", "authors", "journals"):
                    self.assertEqual(data["profile"][key], [], key)
                self.assertEqual(data["zotero"], [])
                impact = data["impact"]
                self.assertEqual((impact["issues"], impact["repeats"]), (0, 0))
                self.assertEqual(impact["sources"], [])
                self.assertEqual(impact["papers"], [])
                self.check_group(impact["overall"])
                self.assertEqual([(g["start"], g["end"]) for g in impact["weeks"]],
                                 [(day(n + 6), day(n)) for n in range(0, days, 7)])
                for group in impact["weeks"]:
                    self.check_group(group)

    async def test_valid_windows_and_personal_session_required(self):
        for days in (0, -7, 14, 29, 85, "invalid"):
            res = await self.api.get(URL, params={"days": days})
            self.assertIn(res.status_code, (400, 422), res.text)
        with patch.object(s, "PERSONAL", False):
            self.assertEqual((await self.api.get(URL)).status_code, 403)
        self.api.cookies.clear()
        self.assertEqual((await self.api.get(URL)).status_code, 401)

    async def test_first_visible_issue_in_window_controls_week_period_and_source(self):
        with s.db() as c:
            s.put(c, dict(type="paper", title="Phonons", journal="Journal A", source="Feed A"), 1, "manual")
            s.put(c, dict(type="paper", title="Conductivity", source="Feed B"), 1, "manual")
            s.put(c, dict(type="paper", title="Interfaces"), 1, "manual")
            issue(c, ago(29), [1])  # An older exposure does not consume the first in this window.
            # A delayed issue created at 01:00 Beijing time, still the preceding date in UTC.
            created = ago(27).replace(hour=1).astimezone(dt.timezone.utc)
            issue(c, created, [1], period=ago(28))
            s.put(c, dict(type="paper", title="Phonons", journal="Later journal"), 1, "manual")
            with patch.object(s, "now", return_value=ago(25)):
                s.activity(c, 1, 1, "save")
            issue(c, ago(7), [1, 2])
            with patch.object(s, "now", return_value=ago(7)):
                s.mark_reading(c, 1, 2, "want")  # Exactly at the issue's timestamp.
            with patch.object(s, "now", return_value=ago(6) - dt.timedelta(seconds=1)):
                s.activity(c, 1, 3, "save")  # Same date, one second before exposure.
            issue(c, ago(6), [2, 3])
            issue(c, ago(0), [1])  # An all-repeat issue still counts.
        impact = (await self.report())["impact"]
        self.assertEqual((impact["issues"], impact["repeats"]), (4, 3))
        self.assertCountEqual(impact["papers"], [
            dict(id=1, period=day(28), generated=day(27), source="Journal A"),
            dict(id=2, period=day(7), generated=day(7), source="Feed B"),
            dict(id=3, period=day(6), generated=day(6), source="未注明来源"),
        ])
        self.check_group(impact["overall"], all=[1, 2, 3], saved=[1], wanted=[2], untouched=[3])
        sources = {g["name"]: g for g in impact["sources"]}
        self.assertEqual(set(sources), {"Journal A", "Feed B", "未注明来源"})
        for week, name, metrics in ((0, "未注明来源", dict(all=[3], untouched=[3])),
                                    (1, "Feed B", dict(all=[2], wanted=[2])),
                                    (3, "Journal A", dict(all=[1], saved=[1]))):
            self.check_group(impact["weeks"][week], **metrics)
            self.check_group(sources[name], **metrics)
        self.check_group(impact["weeks"][2])
        short = (await self.report(7))["impact"]
        self.assertEqual((short["issues"], short["repeats"]), (2, 0))
        self.check_group(short["overall"], all=[1, 2, 3], untouched=[1, 2, 3])

    async def test_feedback_timestamps_overlap_and_withdrawal(self):
        with s.db() as c:
            for i in range(1, 8):
                s.put(c, dict(type="paper", title=f"Thermal transport {i}"), 1, "manual")
            with patch.object(s, "now", return_value=ago(8)):
                s.mark_reading(c, 1, 1, "read")
                s.mark_reading(c, 1, 2, "read")
                s.activity(c, 1, 3, "save")
                s.mark_reading(c, 1, 4, "want")
            issue(c, ago(2), range(1, 8))
            s.rate_paper(c, 1, 1, 5)  # Only the rating is new.
            s.activity(c, 1, 2, "save")  # The stronger read mark predates this window.
            c.execute("INSERT INTO activities VALUES(1,3,'view',?)", (s.stamp(),))
            s.activity(c, 1, 5, "save")
            s.mark_reading(c, 1, 5, "want")
            for doc, rating in ((6, 4), (7, 1)):
                s.mark_reading(c, 1, doc, "read")
                s.rate_paper(c, 1, doc, rating)
            s.mark_reading(c, 1, 7, "dismiss")
        data = await self.report(7)
        self.assertCountEqual(data["profile"]["positive"], [1, 5, 6])
        self.assertEqual(data["profile"]["negative"], [7])
        self.assertEqual(data["profile"]["neutral"], [])
        self.check_group(data["impact"]["overall"], all=range(1, 8), saved=[2, 5], wanted=[5],
                         read=[6, 7], rated=[1, 6, 7], high=[1, 6], low=[7], dismissed=[7], untouched=[3, 4])
        with s.db() as c:
            s.rate_paper(c, 1, 1, 0)
            s.activity(c, 1, 2, "unsave")
            s.activity(c, 1, 5, "unsave")
            s.mark_reading(c, 1, 5, "unmark")
            s.rate_paper(c, 1, 6, 3)
            s.mark_reading(c, 1, 7, "restore")
            s.rate_paper(c, 1, 7, 2)
        data = await self.report(7)
        self.assertEqual(data["profile"]["positive"], [])
        self.assertEqual(data["profile"]["negative"], [7])
        self.assertEqual(data["profile"]["neutral"], [6])
        self.check_group(data["impact"]["overall"], all=range(1, 8), read=[6, 7], rated=[6, 7],
                         low=[7], untouched=[1, 2, 3, 4, 5])

    async def test_only_visible_personal_daily_papers_and_own_marks(self):
        with s.db() as c:
            c.execute("INSERT INTO users(id,name) VALUES(2,'OtherCanary')")
            s.put(c, dict(type="paper", title="Visible"), 0, "manual")
            s.put(c, dict(type="paper", title="HiddenCanary", journal="JournalCanary"), 1, "manual")
            s.put(c, dict(type="clue", topic="paper", title="ClueCanary"), 1, "manual")
            s.put(c, dict(type="paper", title="Other issue"), 0, "manual")
            issue(c, ago(4), [1, 2, 3])
            issue(c, ago(3), [2, 3])
            issue(c, ago(2), [4], kind="weekly")
            issue(c, ago(1), [1, 4], uid=2)
            s.activity(c, 2, 1, "save")
            s.activity(c, 1, 3, "save")
            s.mark_reading(c, 1, 2, "read")
            s.rate_paper(c, 1, 2, 5)
            c.execute("UPDATE evidence SET owner=2 WHERE doc=2")
        data = await self.report()
        self.assertNotIn("Canary", str(data))
        self.assertEqual(data["profile"]["positive"], [])
        impact = data["impact"]
        self.assertEqual((impact["issues"], impact["repeats"]), (1, 0))
        self.assertEqual([o["id"] for o in impact["papers"]], [1])
        self.check_group(impact["overall"], all=[1], untouched=[1])

    async def test_local_file_and_contact_details_do_not_become_source_labels(self):
        with s.db() as c:
            s.put(c, dict(type="paper", title="Transport", journal="D:/PrivateCanary/file.pdf",
                          source="Import"), 1, "manual")
            s.put(c, dict(type="paper", title="Defects", journal="a@PrivateCanary.com",
                          source="https://PrivateCanary.test/path"), 1, "manual")
            issue(c, ago(1), [1, 2])
        report = await self.report()
        self.assertNotIn("PrivateCanary", str(report))
        self.assertCountEqual([r["name"] for r in report["impact"]["sources"]], ["Import", "未注明来源"])

    async def test_zotero_exposes_only_six_enabled_topics_without_contacting_the_library(self):
        terms = [dict(name=f"topic {n}", count=10 - n) for n in range(8)]
        profile = dict(scope="ScopeCanary", collection="ABCDEFGH", count=20, terms=terms,
                       authors=[dict(name="AuthorCanary", count=3)], journals=[dict(name="JournalCanary", count=2)])
        with s.db() as c:
            c.execute("INSERT INTO zotero_profile VALUES(1,1,?)", (s.pack(profile),))
        data = await self.report()
        self.assertCountEqual(data["zotero"], terms[:6])
        self.assertNotIn("Canary", str(data))
        self.assertNotIn("ABCDEFGH", str(data))
        with s.db() as c:
            c.execute("UPDATE zotero_profile SET enabled=0 WHERE uid=1")
        self.assertEqual((await self.report())["zotero"], [])
