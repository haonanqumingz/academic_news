"""Isolated chip digest checks. Never contact a real publisher or send a message."""

import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from defusedxml.common import DefusedXmlException

from labbrief import editions, store as s
from labbrief.feeds import chip_wechat as chip, public_wechat, wechat_articles, wx_directory, wxfeeds
from labbrief.notifications import mobile_evidence

POWER, WAFER = (next(k for k, n in chip.NAMES.items() if n == name)
                for name in ("功率半导体生态圈", "学晶圆"))


def link(feed, num=1):
    return f"https://mp.weixin.qq.com/s?__biz={chip.IDS[feed]}&mid={num}&idx=1&sn={'e'*32}"


def digest(html, issue="https://blog.iccourt.com/?id=260"):
    return f"""<rss><channel><item><title>半导体精选010 | 本周动态</title>
        <link>{issue}</link><pubDate>Tue, 22 Sep 2026 22:12:31 +0800</pubDate>
        <description><![CDATA[{html}]]></description></item></channel></rss>""".encode()


ENTRY = f'<li><p><a href="{link(POWER)}">SiC 器件研究</a></p><p>功率半导体生态圈 · 9月17日</p></li>'


class ChipWechat(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        for ctx in (patch.multiple(s, DATA=home, DB=home / "test.db", PERSONAL=True, DEMO=False),
                    patch.multiple(chip, _cached={}, _expires=0),
                    patch("labbrief.llm.load_config", return_value=None)):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()

    def test_exact_attribution_and_post_date(self):
        mixed = digest(ENTRY + f"""
            <p><strong>02 晶圆制备</strong><span>学晶圆 · 09-03</span>
            <a href="{link(WAFER)}">查看原文</a></p>
            <div><p>1. 栅极技术</p><p>来源：学晶圆 | 2026-08-02</p>
            <p><a href="{link(WAFER, 2)}">阅读</a></p></div>""")
        data = chip.parse(mixed)
        self.assertEqual([row["title"] for row in data["学晶圆"]], ["晶圆制备", "栅极技术"])
        self.assertEqual([row["date"] for row in data["学晶圆"]], ["2026-09-03", "2026-08-02"])
        self.assertEqual(data["功率半导体生态圈"][0]["date"], "2026-09-17")
        for bad in (ENTRY.replace("功率半导体生态圈", "学晶圆"), ENTRY.replace("9月17日", "9月30日"),
                    ENTRY.replace("9月17日", "9月31日"), ENTRY.replace("9月17日", "无日期"),
                    ENTRY.replace(link(POWER), "https://example.com/"),
                    ENTRY.replace("</li>", f'<a href="{link(WAFER)}">其他</a></li>')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                chip.parse(digest(bad))
        with self.assertRaises(ValueError):
            chip.parse(digest(ENTRY, "https://example.com/?id=260"))
        with self.assertRaises(DefusedXmlException):
            chip.parse(b"<!DOCTYPE rss>" + mixed)

    def test_subscribe_cache_identity_and_mobile_recency(self):
        names, providers, _ = wx_directory.directory()
        self.assertIn("部分收录", providers[POWER])
        self.assertEqual(names[POWER], "功率半导体生态圈")
        with s.db() as c:
            self.assertEqual(wxfeeds.subscriptions(c, 1), [])
            rules = s.rules(c, 1)
            rules["topics"]["paper"].update(any=["SiC"], clues=True)
            s.save_rules(c, 1, rules)
        with patch.object(public_wechat, "_download", return_value=digest(ENTRY * 2)) as get, \
                patch.object(wechat_articles, "_preview") as preview:
            self.assertEqual(wechat_articles.resolve(link(POWER))["feed"], POWER)
            preview.assert_not_called()
            result = wxfeeds.change(1, POWER, "follow", "paper")
            self.assertEqual((result["latestDate"], result["count"]), ("2026-09-17", 1))
            self.assertEqual(wxfeeds.sync(POWER, 1)["count"], 1)
            with self.assertRaises(ValueError):
                wxfeeds.change(1, WAFER, "follow", "paper")
            get.assert_called_once_with(chip.INDEX)
        with s.db() as c:
            self.assertEqual(len(wxfeeds.subscriptions(c, 1)), 1)
            items = list(s.visible(c, 1).values())
            for when, expected in [(dt.datetime(2026, 9, 18, 8), 1), (dt.datetime(2026, 10, 1, 8), 0)]:
                editions.record(c, 1, "daily", when, items, "scheduled")
                day = when.date().isoformat()
                self.assertEqual(mobile_evidence.public_posts(c, day, "", subscriptions=False), [])
                posts = mobile_evidence.public_posts(c, day, "", subscriptions=True)
                self.assertEqual(len(posts), expected)
        with patch.object(s, "PERSONAL", False), self.assertRaises(ValueError):
            chip.fetch(POWER)
