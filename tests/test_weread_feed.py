"""Offline bookshelf, feed sync, personal edition and mobile authorization checks."""

import datetime as dt
import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

import mobile_push
from labbrief import personal_backup, store as s
from labbrief.feeds import weread, weread_feed, wxfeeds
from labbrief.notifications import delivery, mobile_evidence


BOOK = "MP_WXS_1234567890"
FEED = "wr-1234567890"
NAME = "订阅号"
LONG = "https://mp.weixin.qq.com/s?__biz=MTIzNDU2Nzg5MA%3D%3D&mid=2247484691&idx=1&sn=" + "a" * 32


class WeReadFeed(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.at = s.now().replace(hour=8, minute=0, second=0, microsecond=0)
        self.day = self.at.date().isoformat()
        stack.enter_context(patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", PERSONAL=True, DEMO=False))
        stack.enter_context(patch.object(s, "now", return_value=self.at))
        stack.enter_context(patch("labbrief.llm.load_config", return_value=None))
        stack.enter_context(patch("socket.getaddrinfo", side_effect=AssertionError("offline")))
        stack.enter_context(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.shelf = stack.enter_context(patch.object(weread, "accounts", return_value=[{"id": BOOK, "name": NAME}]))
        self.fetch = stack.enter_context(patch.object(weread, "articles", return_value=[self.row(1)]))
        s.init()
        with s.db() as c:
            prefs = s.rules(c, 1)
            prefs["topics"]["paper"].update(clues=True, any=["SiC"], limit=1)
            s.save_rules(c, 1, prefs)

    def row(self, n, title="SiC 声子输运", **fields):
        item = dict(title=f"{title} {n}", date=self.day, published=f"{self.day}T07:00:{n:02d}+08:00",
                    url=f"https://mp.weixin.qq.com/s/{n:022d}", excerpt="仅限本机筛选")
        return {**item, **fields}

    def issue(self, c):
        s.put(c, dict(type="paper", title="SiC transport", doi="10.1234/paper", date=self.day,
                      excerpt="Thermal boundary conductance of SiC.", evidence="论文摘要"), 0, "openalex")
        self.assertTrue(delivery.plan(c, 1, "daily", self.at))
        return json.loads(c.execute("SELECT entries FROM editions").fetchone()[0])

    def posts(self, c, enabled=True):
        return mobile_evidence.public_posts(c, self.day, "", subscriptions=enabled)

    def test_only_selected_shelf_account_and_valid_articles(self):
        with patch.object(s, "PERSONAL", False), self.assertRaises(ValueError):
            weread_feed.subscribe(BOOK)
        for invalid in ("MP_WXS_01", "MP_WXS_１", BOOK + "/etc", "https://example.org", None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                weread_feed.subscribe(invalid)
        self.shelf.assert_not_called()
        with self.assertRaisesRegex(ValueError, "书架"):
            weread_feed.subscribe(BOOK + "0")
        self.fetch.assert_not_called()
        self.fetch.return_value = [
            self.row(2, url="http://localhost/"), self.row(4, date=""),
            self.row(5, date=(self.at.date() + dt.timedelta(days=1)).isoformat()),
            self.row(6, url="https://mp.weixin.qq.com/s/short"), dict(self.row(7), title="   "),
        ]
        with self.assertRaises(ValueError):
            weread_feed.subscribe(BOOK)
        with s.db() as c:
            self.assertEqual(wxfeeds.subscriptions(c, 1), [])
        self.fetch.return_value = [self.row(i) for i in range(1, 23)] + [self.row(22)]
        result = weread_feed.subscribe(BOOK)
        self.assertEqual((result["name"], result["feed"], result["count"]), (NAME, FEED, 20))
        with self.assertRaisesRegex(ValueError, "已订阅"):
            weread_feed.subscribe(BOOK)
        with s.db() as c:
            items = s.visible(c, 1).values()
            self.assertEqual({r["title"] for r in items}, {self.row(i)["title"] for i in range(3, 23)})

    def test_sync_preserves_marks_and_isolates_expiry_and_late_unsubscribe(self):
        weread_feed.subscribe(BOOK)
        with s.db() as c:
            doc = next(iter(s.visible(c, 1)))
            c.execute("INSERT INTO activities VALUES(1,?,'save',?)", (doc, s.stamp()))
        self.fetch.side_effect = weread.Unavailable("需要重新扫码")
        wxfeeds.refresh_all()
        with s.db() as c:
            record = wxfeeds.subscriptions(c, 1)[0]
            self.assertEqual((record["error"], record["count"]), ("需要重新扫码", 1))
            self.assertIn("save", s.visible(c, 1)[doc]["activity"])
            self.assertEqual([r["title"] for r in self.issue(c) if r["type"] == "paper"], ["SiC transport"])
        self.fetch.side_effect = None
        self.fetch.return_value = [self.row(1), self.row(2)]
        wxfeeds.refresh_all()
        self.fetch.assert_called_with(BOOK, NAME)
        with s.db() as c:
            self.assertEqual(wxfeeds.subscriptions(c, 1)[0]["count"], 2)
            self.assertIsNone(wxfeeds.subscriptions(c, 1)[0]["error"])
            self.assertIn("save", s.visible(c, 1)[doc]["activity"])

        def revoke(*args):
            wxfeeds.change(1, FEED, "remove", "")
            return [self.row(3)]

        self.fetch.side_effect = revoke
        wxfeeds.refresh_all()
        with s.db() as c:
            self.assertEqual(wxfeeds.subscriptions(c, 1), [])
            self.assertTrue(s.visible(c, 1)[doc]["archivedFeed"])
            self.assertEqual(c.execute("SELECT count(*) FROM evidence WHERE source=?", ("wx:" + FEED,)).fetchone()[0], 2)
            self.assertEqual(self.posts(c), [])

    def test_daily_interest_filter_public_fields_and_revalidation(self):
        self.fetch.return_value = [
            self.row(1, url=self.row(1)["url"] + "?scene=3", private_field="不可保存"),
            self.row(2, "课程报名 SiC"), self.row(3, "植物基因组学"),
            self.row(4, date=(self.at.date() - dt.timedelta(days=8)).isoformat()),
            self.row(5, "晶格输运", excerpt="SiC 仅限本机筛选"),
        ]
        weread_feed.subscribe(BOOK)
        with s.db() as c:
            entries = self.issue(c)
            self.assertEqual(len(entries), 3)
            self.assertEqual({r["title"] for r in entries if r.get("wx")},
                             {self.row(1)["title"], "晶格输运 5"})
            self.assertEqual(self.posts(c, False), [])
            posts = self.posts(c)
            self.assertEqual(len(posts), 2)
            self.assertTrue(all(set(p) == {"title", "date", "source", "link"} for p in posts))
            self.assertNotIn("仅限本机", str(posts))
            self.assertNotIn("scene=", str(posts))
            self.assertNotIn("不可保存", str([r[0] for r in c.execute("SELECT payload FROM evidence")]))
            doc = next(e["id"] for e in entries if e.get("wx"))
            c.execute("INSERT INTO wx_post_votes VALUES(?,-1,?)", (doc, s.stamp()))
            self.assertEqual(len(self.posts(c)), 1)
            c.execute("UPDATE evidence SET payload=json_set(payload,'$.evidence','其他') WHERE source=?", ("wx:" + FEED,))
            self.assertEqual(self.posts(c), [])

    def test_backup_round_trip_without_session(self):
        weread_feed.subscribe(BOOK)
        backup = personal_backup.create()
        wxfeeds.change(1, FEED, "remove", "")
        personal_backup.restore(backup)
        with s.db() as c:
            saved = wxfeeds.subscriptions(c, 1)[0]
            self.assertEqual((saved["name"], saved["feed"]), (NAME, FEED))
            self.assertEqual(len(s.visible(c, 1)), 1)
        self.fetch.assert_called_once()

    def test_public_long_link_is_bound_to_book_at_sync_and_send(self):
        other = LONG.replace("MTIzNDU2Nzg5MA", "MTIzNDU2Nzg5MQ")
        for invalid in (other, LONG + "&__biz=MTIzNDU2Nzg5MA", LONG + "&idx=2", LONG[:-1]):
            self.assertEqual(wxfeeds.weread_link(BOOK, invalid), "")
        self.assertEqual(wxfeeds.weread_link(BOOK, LONG.replace("%3D", "=")), LONG)
        self.fetch.return_value = [self.row(1, url=LONG + "&scene=3&pass_ticket=private"),
                                   self.row(2, url=other)]
        self.assertEqual(weread_feed.subscribe(BOOK)["count"], 1)
        with s.db() as c:
            self.issue(c)
            self.assertEqual([p["link"] for p in self.posts(c)], [LONG])
            # Even if both the edition and its evidence change, a different
            # public account must not inherit this subscription's permission.
            c.execute("UPDATE evidence SET payload=replace(payload,?,?)", (LONG, other))
            c.execute("UPDATE editions SET entries=replace(entries,?,?)", (LONG, other))
            self.assertEqual(self.posts(c), [])

    @patch("mobile_push._preferences", return_value=("SCT123OfflineTestOnly", True, "links"))
    @patch("mobile_push._posts_enabled", return_value=True)
    @patch("mobile_push.HTTPSConnection")
    def test_morning_refresh_supplies_new_matching_post_once(self, https, posts, config):
        conn = https.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"code":0}'
        self.fetch.return_value = [self.row(1, "历史学研究")]
        weread_feed.subscribe(BOOK)
        self.fetch.return_value += [self.row(2, url=LONG), self.row(3, "SiC wr_skey=private")]
        wxfeeds.refresh_all()
        with s.db() as c:
            self.issue(c)
        mobile_push.auto_daily(self.day)
        mobile_push.auto_daily(self.day)
        conn.request.assert_called_once()
        body = parse_qs(conn.request.call_args.args[2].decode("ascii"))["desp"][0]
        for expected in ("SiC transport", NAME, self.row(2)["title"], LONG):
            self.assertIn(expected, body)
        for private in ("历史学研究", "仅限本机筛选", "wr_skey", BOOK, FEED):
            self.assertNotIn(private, body)
