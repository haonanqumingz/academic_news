"""Exercise subscriptions and morning delivery without contacting external services."""

import asyncio
import base64
import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import requests

import server
from labbrief import editions, store as s
from labbrief.feeds import ai4mat, sources, wxfeeds
from labbrief.notifications import delivery
from labbrief.recommendations import editor

FEED = "gh_abcd01234567.xml"
XML = """<rss><channel>
<item><title>分子动力学研究</title><link>https://mp.weixin.qq.com/s/first</link></item>
<item><title>即将开讲：分子动力学</title><link>https://mp.weixin.qq.com/s/ad</link></item>
<item><title>限时优惠</title><link>https://example.org/not-wechat</link></item>
</channel></rss>""".encode()


class Feeds(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for scope in [
            patch.multiple(s, DATA=home, DB=home / "team.sqlite3", DEMO=False),
            patch.dict(
                os.environ, LAB_DELIVERY_UIDS="1", LAB_SEND="1", LAB_BOT="1", LAB_WEB_CATCHUP="1"
            ),
            patch("labbrief.feeds.sources.fetch", return_value=XML),
        ]:
            mock = scope.start()
            self.addCleanup(scope.stop)
        self.fetch = mock
        s.init()
        (home / "wx-catalog.json").write_text(
            json.dumps([dict(Id=FEED, Title="材料观察", Links="https://invalid.example/")]),
            encoding="utf-8",
        )
        with s.db() as c:
            for n in (1, 2):
                c.execute(
                    "INSERT INTO users(id,name,admin,password,wecom) VALUES(?,?,?,?,?)",
                    (n, str(n), int(n == 1), "fake", "u" + str(n)),
                )
            c.execute("UPDATE switches SET enabled=1 WHERE code IN ('delivery','bot')")
        self.at = s.now().replace(hour=8, minute=0, second=0, microsecond=0)

    def test_catalog_is_allowlisted(self):
        for key in ("../README.md", "https://example.org", "gh_000000000000.xml"):
            with self.assertRaises(ValueError):
                wxfeeds.change(1, key, "follow", "paper")
        self.fetch.assert_not_called()
        self.assertEqual(wxfeeds.change(1, FEED, "follow", "paper")["count"], 2)
        self.fetch.assert_called_once_with(wxfeeds.sources.WX + FEED)
        self.fetch.side_effect = TimeoutError
        self.assertTrue(wxfeeds.change(1, FEED, "sync", "")["error"])
        with s.db() as c:
            self.assertEqual(len(s.visible(c, 1)), 2)
            self.assertTrue(wxfeeds.subscriptions(c, 1)[0]["success"])

    def test_latest_ten_for_both_wechat_routes_only(self):
        self.fetch.return_value = (
            "<rss><channel>"
            + "".join(
                f"<item><title>新闻 {h}</title><link>https://mp.weixin.qq.com/s/{h}</link>"
                f"<pubDate>2026-12-18T{h:02}:00:00+08:00</pubDate></item>"
                for h in [*range(13), 12]
            )
            + "</channel></rss>"
        ).encode()
        for rows in [wxfeeds.fetch_feed(FEED), sources.read_source("wxai")]:
            self.assertEqual([r["title"] for r in rows], [f"新闻 {n}" for n in range(12, 2, -1)])
        self.assertEqual(len(sources.read_source("hf")), 14)
        self.assertEqual(wxfeeds.change(1, FEED, "follow", "ai")["count"], 10)

    def test_public_post_links_remove_tracking_and_reject_invalid_targets(self):
        base = "https://mp.weixin.qq.com/s?__biz=MjM5MDIyMQ%3D%3D&mid=321&idx=1&sn=" + "a"*32
        self.assertEqual(wxfeeds.article_link(base + "&scene=9&chksm=test"), base)
        for link in (base.replace("https://", "https://abc@"), base + "&idx=2",
                     base.replace("mp.weixin.qq.com", "example.org"), base.replace("321", "x"),
                     base.split("&sn")[0], "MP_WXS_12345678", "https://mp.weixin.qq.com/s/abc"):
            self.assertEqual(wxfeeds.article_link(link), "")
        self.assertEqual(wxfeeds.article_link("http://mp.weixin.qq.com/s/" + "a"*22 + "?scene=1"),
                         "https://mp.weixin.qq.com/s/" + "a"*22)

    def test_public_feed_fallback_reads_only_same_github_file(self):
        data = json.dumps({"encoding": "base64", "content": base64.b64encode(XML).decode()}).encode()
        response = requests.Response()
        response.status_code = 503
        self.fetch.side_effect = [requests.HTTPError(response=response), data]
        self.assertEqual(sources.wechat_data("channels/" + FEED), XML)
        self.assertEqual(self.fetch.call_args.args[0],
                         "https://api.github.com/repos/osnsyc/Wechat-Scholar/contents/channels/" + FEED)
        response.status_code = 429
        self.fetch.side_effect = requests.HTTPError(response=response)
        with self.assertRaises(requests.HTTPError):
            sources.wechat_data("channels/" + FEED)
        with self.assertRaises(ValueError):
            sources.wechat_data("../README.md")
        self.assertEqual(self.fetch.call_count, 3)

    def test_personal_public_sources_consider_more_than_the_first_ten(self):
        self.fetch.return_value = ("<rss><channel>" + "".join(
            f"<item><title>论文 {i}</title><link>https://mp.weixin.qq.com/s/{i:022d}</link>"
            f"<pubDate>2026-12-18T10:{i:02}:00+08:00</pubDate></item>" for i in range(55)
        ) + "</channel></rss>").encode()
        with patch.dict(os.environ, LAB_MODE="personal"):
            posts = sources.read_source("wxmat")
            self.assertEqual(len(posts), 50)
            self.assertEqual(posts[27]["title"], "论文 27")
            self.assertEqual(len(wxfeeds.fetch_feed(FEED)), 10)

    def test_attribution_and_index_cache(self):
        sample = """<title>晶体结构 - 文章   开物量子开发者社区 </title>
        <div class="y_ya22h">2026-05-20 22:09:14</div>
        <p>文章改编转载自微信公众号：AI4Mat前沿</p>
        <p>原文链接：<a href="#">https://mp.weixin.qq.com/s/0123456789abcdefghijkl?scene=1</a></p>"""
        self.assertEqual(wxfeeds.catalog()[ai4mat.KEY], "AI4Mat前沿")
        self.assertIsNone(ai4mat.parse("1", sample.replace("AI4Mat前沿", "其他账号").encode()))
        self.assertIsNone(ai4mat.parse("1", sample.replace("mp.weixin.qq.com", "example.org").encode()))
        index = b'<a class="y_tit" href="forum.php?mod=viewthread&amp;tid=789&amp;extra=page">'
        self.fetch.side_effect = lambda url: index if url == ai4mat.LIST else sample.encode()
        self.assertEqual(wxfeeds.change(1, ai4mat.KEY, "follow", "paper")["count"], 1)
        self.fetch.reset_mock()
        self.assertEqual(len(wxfeeds.fetch_feed(ai4mat.KEY)), 1)
        self.fetch.assert_not_called()
        with s.db() as c:
            row = s.visible(c, 1)[1]
            self.assertIn("转载", row["evidence"])
            self.assertTrue(row["index_url"].startswith(ai4mat.THREAD))
            self.assertFalse(s.visible(c, 0))

    def test_follows_and_marks_are_private(self):
        wxfeeds.change(1, FEED, "follow", "paper")
        with s.db() as c:
            self.assertFalse(s.visible(c, 0))
            self.assertFalse(s.visible(c, 2))
            self.assertEqual([x["id"] for x in editor.selection(c, 1)[0]], [1])
            s.activity(c, 1, 1, "save")
        wxfeeds.change(2, FEED, "follow", "ai")
        server.mark_ad(1, True, {"id": 1})
        server.mark_ad(2, False, {"id": 1})
        self.fetch.reset_mock()
        wxfeeds.refresh_all()
        self.fetch.assert_called_once()
        with s.db() as c:
            self.assertEqual([x["id"] for x in editor.selection(c, 1)[0]], [2])
            self.assertEqual([x["topic"] for x in editor.selection(c, 2)[0]], ["ai"])
            self.assertTrue(s.visible(c, 2)[2]["blocked"])
        wxfeeds.change(1, FEED, "remove", "")
        with s.db() as c:
            self.assertEqual(list(s.visible(c, 1)), [1])
            self.assertIn("save", s.visible(c, 1)[1]["activity"])
            self.assertEqual(len(s.visible(c, 2)), 2)
            self.assertFalse(editor.selection(c, 1)[0])

    def test_existing_feed_and_nonwechat(self):
        with s.db() as c:
            p = s.rules(c, 1)
            p["topics"]["paper"]["clues"] = True
            for code, kind in (("wxmat", "clue"), ("npj", "paper")):
                s.put(
                    c,
                    dict(topic="paper", type=kind, title="即将开讲：机器学习分子动力学", source=code),
                    0,
                    code,
                )
            self.assertEqual([x["id"] for x in editor.selection(c, 1, p)[0]], [2])
            self.assertFalse(wxfeeds.ad_reason("招聘市场变化中的机器学习应用"))
            self.assertTrue(wxfeeds.ad_reason("推荐顶配4U 8卡GPU服务器平台！"))
            self.assertFalse(wxfeeds.ad_reason("GPU服务器的散热模拟方法"))

    def test_only_selected_user_sent(self):
        with s.db() as c:
            s.put(c, dict(title="Shared news", type="ai", source="Lab"), 0, "manual")
        send = AsyncMock(return_value="accepted")
        asyncio.run(delivery.tick(self.at, send))
        asyncio.run(delivery.tick(self.at, send))
        send.assert_awaited_once()
        self.assertEqual(send.await_args.args[0], "u1")
        with s.db() as c:
            states = dict(c.execute("SELECT uid,state FROM deliveries"))
            self.assertEqual(states, {0: "preview", 1: "accepted", 2: "preview"})

    def test_paired_group_and_admin_only(self):
        os.environ.update(LAB_DELIVERY_UIDS="1,0", LAB_SEND_GROUP="1")
        with s.db() as c:
            c.execute("UPDATE wecom_config SET room='test-group'")
            s.put(c, dict(type="ai", title="Public news"), 0, "manual")
        wxfeeds.change(1, FEED, "follow", "paper")
        with patch("labbrief.notifications.wecom.client", new=AsyncMock()) as bot:
            bot.send_message.return_value = {"errcode": 0}
            asyncio.run(delivery.tick(self.at))
            asyncio.run(delivery.tick(self.at))
            calls = bot.send_message.await_args_list
            self.assertCountEqual([x.args[0] for x in calls], ["u1", "u1", "test-group"])
            for call in calls:
                body = s.pack(call.args[1])
                self.assertNotIn("即将开讲", body)
                if call.args[0] == "test-group":
                    self.assertNotIn("分子动力学研究", body)
            self.assertTrue(any("分子动力学研究" in s.pack(call.args) for call in calls))

    def test_late_start_makes_web_copy_only(self):
        wxfeeds.change(1, FEED, "follow", "paper")
        delivery.catch_up(self.at + dt.timedelta(hours=1))
        with s.db() as c:
            issue = editions.read(c, 1, self.at.date().isoformat(), "daily")
            self.assertEqual(issue["mode"], "catchup")
            self.assertEqual(len(issue["entries"]), 1)
            self.assertEqual(
                c.execute("SELECT state FROM deliveries WHERE uid=1").fetchone()[0], "preview"
            )
