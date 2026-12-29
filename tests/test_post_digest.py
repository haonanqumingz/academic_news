"""Offline checks for the optional WeChat post guides."""
import unittest
from unittest.mock import patch

from labbrief.notifications import mobile_digest as digest


class PostDigestTests(unittest.TestCase):
    def setUp(self):
        self.body = "论文导读"
        self.posts = [dict(title=f"推文{i}", source="研究通讯", date="2026-01-01",
                           link=f"https://mp.weixin.qq.com/s/{i:022d}") for i in (1, 2, 3)]
        self.note = dict(summary="比较了两组样品。", relevance="可参考样品分组方式。")

    def test_legacy_entries_and_malformed_guides(self):
        expected = (self.body + "\n\n---\n\n**公众号精选**"
                    "\n\n[推文1](https://mp.weixin.qq.com/s/0000000000000000000001)  \n研究通讯 · 2026-01-01")
        post = self.posts[0]
        self.assertEqual(digest.append_posts(self.body, [post]), (expected, 1))
        for bad in (None, "text", {}, dict(self.note, summary=" "), dict(self.note, relevance=7),
                    dict(self.note, relevance="文" * 151)):
            with self.subTest(guide=bad):
                self.assertEqual(digest.append_posts(self.body, [dict(post, guide=bad)]), (expected, 1))

    def test_legacy_guides_belong_to_their_links_and_only_display_two_fields(self):
        self.posts[0]["guide"] = dict(self.note, summary="比较 [A] & B。", evidence="内部证据")
        self.posts[1]["guide"] = dict(self.note, relevance="先检查 *温度*。")
        body, count = digest.append_posts(self.body, self.posts)
        self.assertEqual(count, 2)
        for tag in ("**主要内容**", "**参考价值**", "AI 导读 · 基于推文节选"):
            self.assertEqual(body.count(tag), 2)
        first, second = body.split("[推文2]")
        self.assertIn(r"比较 \[A\] &amp; B。", first)
        self.assertIn(r"先检查 \*温度\*。", second)
        self.assertNotIn("内部证据", body)
        self.assertNotIn("推文3", body)

    def test_quantitative_results_stay_with_their_guide_and_escape_markdown(self):
        result = "300 K 下，[A] & B 的均值升高约 66%。其中 96.3% 的增量来自面内振动。"
        self.posts[0]["guide"] = dict(self.note, results=result, evidence="内部证据", raw="原文节选")
        self.posts[1]["guide"] = self.note
        body, count = digest.append_posts(self.body, self.posts)
        self.assertEqual(count, 2)
        first, second = body.split("[推文2]")
        self.assertIn("**主要内容**　比较了两组样品。\n\n**关键结果**　"
                      r"300 K 下，\[A\] &amp; B 的均值升高约 66%。其中 96.3% 的增量来自面内振动。"
                      "\n\n**科研建议**　可参考样品分组方式。", first)
        self.assertNotIn("内部证据", body)
        self.assertNotIn("原文节选", body)
        self.assertNotIn("**关键结果**", second)

    def test_invalid_results_keep_summary_and_advice(self):
        post = dict(self.posts[0], guide=self.note)
        legacy = digest.append_posts(self.body, [post])
        for result in (None, {}, [], 7, "", "  ", "1% \n#伪标题", "1" * 241):
            with self.subTest(result=result):
                post["guide"] = dict(self.note, results=result)
                self.assertEqual(digest.append_posts(self.body, [post]), legacy)

    def test_results_get_only_the_bytes_left_after_both_guides(self):
        for post in self.posts[:2]:
            post["guide"] = self.note
        basic, _ = digest.append_posts(self.body, self.posts)
        result = "温度为 300 K，平均值提高约 66%。"
        self.posts[0]["guide"] = dict(self.note, results=result)
        with_first, _ = digest.append_posts(self.body, self.posts)
        self.assertIn(result, with_first)
        with patch.object(digest, "MAX_BYTES", len(with_first.encode()) - 1):
            self.assertEqual(digest.append_posts(self.body, self.posts), (basic, 2))
        self.posts[1]["guide"] = dict(self.note, results="样品均值为 9.1。")
        with patch.object(digest, "MAX_BYTES", len(with_first.encode())):
            self.assertEqual(digest.append_posts(self.body, self.posts), (with_first, 2))

    def test_unicode_budget_reserves_both_links_before_first_guide(self):
        links, _ = digest.append_posts(self.body, self.posts)
        self.posts[0]["guide"] = self.note
        first, _ = digest.append_posts(self.body, self.posts)
        self.posts[1]["guide"] = self.note
        with patch.object(digest, "MAX_BYTES", len(first.encode()) - 1):
            self.assertEqual(digest.append_posts(self.body, self.posts), (links, 2))
        with patch.object(digest, "MAX_BYTES", len(first.encode())):
            self.assertEqual(digest.append_posts(self.body, self.posts), (first, 2))
        with patch.object(digest, "MAX_BYTES", len(self.body.encode())):
            self.assertEqual(digest.append_posts(self.body, self.posts), (self.body, 0))
