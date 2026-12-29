"""Offline personal mobile delivery tests. Only synthetic keys and fake HTTP replies."""

import datetime as dt
import json
import os
import socket
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import AsyncMock, MagicMock, call, patch
from urllib.parse import parse_qs

import mobile_push as push
from labbrief import config_storage, editions, store as s
from labbrief.feeds import github_digest, public_wechat, research_wechat, wxfeeds
from labbrief.notifications import delivery, mobile_digest

KEY = "SCT123OfflineTestOnly"
EMPTY = {"configured": False, "enabled": False, "last": None}
PAPER = dict(type="paper", title="SiC transport", doi="10.1234/paper")


class MobilePushTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.at = s.now().replace(hour=8, minute=0, second=0, microsecond=0)
        self.day = self.at.date().isoformat()
        for ctx in (
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True),
            patch.dict(os.environ, LAB_SEND="0", LAB_BOT="0", LAB_WEB_CATCHUP="1", LAB_MODEL=""),
            patch("labbrief.store.now", return_value=self.at),
            patch("socket.getaddrinfo", side_effect=AssertionError("offline")),
            patch("socket.socket.connect", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        https = patch("mobile_push.HTTPSConnection")
        self.https = https.start()
        self.addCleanup(https.stop)
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"code":0}'
        s.init()

    def form(self):
        self.https.assert_called_with("sctapi.ftqq.com", timeout=10)
        self.conn.set_debuglevel.assert_called_with(0)
        method, path, data, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", f"/{KEY}.send"))
        self.assertEqual(headers["Content-Type"], "application/x-www-form-urlencoded")
        values = parse_qs(data.decode("ascii"))
        self.assertEqual(set(values), {"channel", "title", "desp"})
        self.assertEqual(values["channel"], ["9"])
        return values["title"][0], values["desp"][0]

    def issue(self, n=5):
        with s.db() as c:
            ids = []
            for index in range(1, n + 1):
                doc = s.put(c, dict(
                    type="paper", title=f"Thermal boundary conductance [test] {index}",
                    authors="Public Author; Second Author", journal="Test Letters",
                    date="2025-04-10", doi=f"10.1234/news{index}",
                    excerpt="We performed measurements. We found an increase of 12% at 300 K." if index != 3 else "",
                    evidence="论文摘要" if index != 3 else "仅题录",
                ), 0, "openalex")
                ids.append(doc)
            items = s.visible(c, 1)
            entries = [dict(items[i], summary="Private review", reason="Private project", journal="Hidden",
                            headline="Hidden summary", actions=["Private action"]) for i in ids]
            editions.record(c, 1, "daily", self.at, entries, "web")
            push.queue_daily(c, self.day)
        return ids

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_old_profiles_keep_link_scope_and_format_changes_are_protected(self):
        path = config_storage.user_path("mobile_push", 1)
        config_storage.write(path, {"enabled": True, "sendkey": KEY})
        self.assertEqual(push.public_config()["format"], "links")
        self.assertFalse(push.public_config()["wechatPosts"])
        with patch("labbrief.notifications.mobile_review.review") as review:
            self.issue()
            push.push_today()
            self.assertNotIn("Public Author", self.form()[1])
            self.assertNotIn("12%", self.form()[1])
            review.assert_not_called()
        for mode in ("digest", "review", "deepseek", "links"):
            saved = push.configure("", True, mode)
            self.assertEqual(saved["format"], mode)
            self.assertNotIn(KEY, str(saved))
            self.assertNotIn(KEY.encode(), path.read_bytes())
            self.assertEqual(push.public_config()["format"], mode)
        with self.assertRaises(ValueError):
            push.configure("", True, "unknown")
        self.assertTrue(push.configure("", True, "deepseek", True)["wechatPosts"])
        self.assertFalse(push.public_config()["wechatSubscriptions"])
        self.assertTrue(push.configure("", True, "deepseek", True, True)["wechatSubscriptions"])
        self.assertNotIn(KEY.encode(), path.read_bytes())
        with self.assertRaises(ValueError):
            push.configure("", True, "deepseek", False, True)
        self.assertFalse(push.configure("", True, "deepseek", False)["wechatPosts"])
        self.assertFalse(push.public_config()["wechatSubscriptions"])

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_post_guides_have_separate_consent(self):
        for enabled, mode, posts, guides in [(False, "deepseek", True, True), (True, "links", True, True),
                                              (True, "deepseek", False, True), (True, "deepseek", True, 1)]:
            with self.assertRaises(ValueError):
                push.configure(KEY, enabled, mode, posts, False, guides)
        self.assertFalse(push.configure(KEY, True, "deepseek", True)["wechatGuides"])
        self.assertTrue(push.configure("", True, "deepseek", True, False, True)["wechatGuides"])
        self.assertFalse(push.configure("", True, "deepseek", True)["wechatGuides"])

    @patch("mobile_push._deepseek_notes", return_value={})
    @patch("labbrief.notifications.post_review.review")
    @patch("labbrief.feeds.post_content.selected")
    def test_post_guides_cached_without_excerpts_and_rechecked(self, fetch, review, papers):
        push.configure(KEY, True, "deepseek", True, False, True)
        self.issue_with_posts()
        note = dict(summary="推文比较两种材料的导热变化。", relevance="可按样品厚度分组核对导热变化。",
                    results="相同厚度时，样品的热导率提高了 18%。")
        fetch.side_effect = lambda posts: {p["link"]: "不应存储此段文字。" * 12 for p in posts}
        review.side_effect = lambda posts, words: {p["link"]: note for p in posts}
        push._prepare_post_guides(self.day, push._preferences(), manual=False)
        push._send(daily=True, auto_date=self.day)
        self.assertEqual(self.form()[1].count(note["summary"]), 2)
        self.assertEqual(self.form()[1].count(note["results"]), 2)
        fetch.assert_called_once()
        review.assert_called_once()
        with s.db() as c:
            rows = list(map(tuple, c.execute("SELECT * FROM post_guides")))
            self.assertEqual(len(rows), 2)
            self.assertNotIn("不应存储此段文字", str(rows))
            posts = push.mobile_evidence.public_posts(c, self.day, KEY)
            self.assertNotIn("guide", push.post_guides.attach(c, posts, ["其他领域"], KEY)[0])
            words = push._post_words(c)
            c.execute("UPDATE post_guides SET note='bad'")
            self.assertEqual(push.post_guides.attach(c, posts, words, KEY), posts)

    @patch("mobile_push._deepseek_notes", return_value={})
    @patch("labbrief.notifications.post_review.review", side_effect=TimeoutError())
    @patch("labbrief.feeds.post_content.selected")
    def test_post_guides_budget_survives_model_failure_and_interest_change(self, fetch, review, papers):
        push.configure(KEY, True, "deepseek", True, False, True)
        self.issue_with_posts()
        fetch.side_effect = lambda posts: {p["link"]: "介绍新的传热研究。" * 10 for p in posts}
        push._prepare_post_guides(self.day, push._preferences(), manual=False)
        with s.db() as c:
            rule = s.rules(c, 1)
            rule["topics"]["paper"]["any"].append("新兴趣")
            s.save_rules(c, 1, rule)
        push._send(daily=True, auto_date=self.day)
        self.assertIn("热传导研究", self.form()[1])
        self.assertNotIn("AI 导读 · 基于推文节选", self.form()[1])
        fetch.assert_called_once()
        review.assert_called_once()

    @patch("mobile_push._deepseek_notes", return_value={})
    @patch("labbrief.notifications.post_review.review")
    @patch("labbrief.feeds.post_content.selected")
    def test_post_guide_revoked_during_fetch(self, fetch, review, papers):
        push.configure(KEY, True, "deepseek", True, False, True)
        self.issue_with_posts()

        def cancel(posts):
            push.configure("", True, "deepseek", True)
            return {p["link"]: "介绍新的传热研究。" * 10 for p in posts}

        fetch.side_effect = cancel
        push._send(daily=True, auto_date=self.day)
        fetch.assert_called_once()
        review.assert_not_called()
        self.assertIn("热传导研究", self.form()[1])

    def issue_with_posts(self):
        with s.db() as c:
            # Existing installations may still attach selected built-in feeds.
            c.execute("DELETE FROM switches WHERE code='topic_search'")
            c.execute("UPDATE switches SET enabled=1 WHERE code IN ('wxmat','wxmse','npj')")
            rules = s.rules(c, 1)
            rules["topics"]["paper"].update(clues=True, any=["热传导", "SiC transport"])
            s.save_rules(c, 1, rules)
            s.put(c, dict(PAPER, date=self.day, excerpt="Heat flux was measured.", evidence="论文摘要"), 0, "npj")
            for n, code in enumerate(("wxmat", "wxmse", "wx:personal"), 1):
                s.put(c, dict(type="clue", topic="paper", date=self.day, title=f"热传导研究 {n}",
                              source="材料人" if code != "wxmse" else "材料科学与工程",
                              excerpt="不发送的摘录", url=f"https://mp.weixin.qq.com/s/{n:022d}?scene=23"),
                      int(code.startswith("wx:")), code)
            items = list(s.visible(c, 1).values())
            editions.record(c, 1, "daily", self.at, items, "scheduled")
            push.queue_daily(c, self.day)

    def test_public_posts_recheck_interests_after_preparing_issue(self):
        self.issue_with_posts()
        with s.db() as c:
            self.assertEqual(len(push.mobile_evidence.public_posts(c, self.day, KEY)), 2)
            prefs = s.rules(c, 1)
            prefs["topics"]["paper"]["exclude"] = ["热传导"]
            s.save_rules(c, 1, prefs)
            self.assertEqual(push.mobile_evidence.public_posts(c, self.day, KEY), [])

    def test_public_posts_suppress_a_recent_negative_vote_without_revoking_the_entire_feed(self):
        self.issue_with_posts()
        with s.db() as c:
            c.execute("INSERT INTO wx_post_votes VALUES(2,-1,?)", (s.stamp(),))
            posts = push.mobile_evidence.public_posts(c, self.day, KEY)
            self.assertEqual([x["title"] for x in posts], ["热传导研究 2"])
            c.execute("DROP TABLE wx_post_votes")
            self.assertEqual(len(push.mobile_evidence.public_posts(c, self.day, KEY)), 2)

    def subscribed_issue(self):
        with s.db() as c:
            rules = s.rules(c, 1)
            rules["topics"]["paper"].update(clues=True, any=["界面热导", "SiC"], limit=1)
            s.save_rules(c, 1, rules)
            s.put(c, dict(PAPER, date=self.day, excerpt="Thermal boundary conductance of SiC.",
                          evidence="论文摘要"), 0, "openalex")
        for n, feed in enumerate(research_wechat.NAMES, 1):
            row = dict(type="clue", topic="paper", date=self.day, title=f"SiC 界面热导 {n}",
                       excerpt="不会外发的摘录", url=f"https://mp.weixin.qq.com/s/{n:022d}?scene=3")
            extra = [dict(row, title="广告", url="https://mp.weixin.qq.com/s/" + "d"*22),
                     dict(row, date="", url="https://mp.weixin.qq.com/s/" + "e"*22),
                     dict(row, title="SiC 界面热导培训班", url="https://mp.weixin.qq.com/s/" + "t"*22)]
            with patch.object(wxfeeds, "fetch_feed", return_value=[row, *extra]):
                wxfeeds.change(1, feed, "follow", "paper")
        with s.db() as c:
            self.assertTrue(delivery.plan(c, 1, "daily", self.at))
            entries = json.loads(c.execute("SELECT entries FROM editions").fetchone()[0])
            self.assertEqual({x["wxFeed"] for x in entries if x.get("wx")}, set(research_wechat.NAMES))

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_subscriptions_share_one_daily_message_without_entering_model(self, prefs):
        self.subscribed_issue()
        with (patch.object(push, "_posts_enabled", return_value=True),
              patch.object(push.mobile_review, "_deepseek", return_value="{}") as model):
            push.auto_daily(self.day)
            push.auto_daily(self.day)
        self.conn.request.assert_called_once()
        model.assert_called_once()
        self.assertEqual(len(json.loads(model.call_args.args[1])), 1)
        self.assertNotIn("界面热导", model.call_args.args[1])
        title, body = self.form()
        self.assertIn("推文 2 篇", title)
        self.assertEqual(body.count("https://mp.weixin.qq.com/s/"), 2)
        for name in research_wechat.NAMES.values():
            self.assertIn(name, body)
        for text in ("不会外发的摘录", "培训班", "scene=", "scholar-friends-index", KEY):
            self.assertNotIn(text, body)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_unsubscribe_or_hide_during_connection_excludes_private_feeds(self, prefs):
        self.subscribed_issue()
        def revoke():
            wxfeeds.change(1, "scholar-friends-index", "remove", "")
            with s.db() as c:
                c.execute("""INSERT INTO wx_marks SELECT 1,doc,1 FROM evidence
                             WHERE source='wx:computational-materials-index'""")
        self.conn.connect.side_effect = revoke
        with patch.object(push, "_posts_enabled", return_value=True):
            push.auto_daily(self.day)
        self.assertIn("SiC transport", self.form()[1])
        self.assertNotIn("公众号精选", self.form()[1])

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_old_posts_grant_does_not_authorize_subscriptions_and_revocation_keeps_papers(self):
        config_storage.write(push._path(), {"sendkey": KEY, "enabled": True, "wechatPosts": True})
        self.assertFalse(push.public_config()["wechatSubscriptions"])
        self.subscribed_issue()
        push.configure("", True, "links", True, True)
        self.conn.connect.side_effect = lambda: push.configure("", True, "links", True, False)
        push.auto_daily(self.day)
        self.conn.request.assert_called_once()
        self.assertIn("SiC transport", self.form()[1])
        self.assertNotIn("公众号精选", self.form()[1])

    def test_only_current_public_rss_and_catalog_metadata_can_leave(self):
        feed = next(f for f in wxfeeds.account_ids() if f not in wxfeeds.builtins({}))
        name = wxfeeds.catalog()[feed]
        url = "https://public.example.org/thermal.xml"
        row = dict(type="clue", topic="paper", title="SiC 声子研究", date=self.day,
                   url="https://mp.weixin.qq.com/s/" + "r"*22)
        with patch.object(public_wechat, "_read", return_value=("材料快讯", "", [row])):
            public_wechat.subscribe(url)
        with patch.object(wxfeeds, "fetch_feed", return_value=[
                dict(row, title="SiC 界面研究", url=row["url"][:-1] + "b")]):
            wxfeeds.change(1, feed, "follow", "paper")
        with s.db() as c:
            rules = s.rules(c, 1)
            rules["topics"]["paper"].update(clues=True, any=["SiC"])
            s.save_rules(c, 1, rules)
            for i, source in enumerate(("bookmark", "wechrss-legacy", "rss-no-registration")):
                c.execute("INSERT INTO wx_subs(uid,feed,name,topic) VALUES(1,?,'不应外发','paper')", (source,))
                s.put(c, dict(row, title=f"SiC 私人条目 {i}", source="不应外发", url=row["url"][:-1]+str(i)),
                      1, "wx:" + source)
            editions.record(c, 1, "daily", self.at, list(s.visible(c, 1).values()), "web")
            def selected():
                return push.mobile_evidence.public_posts(c, self.day, KEY, subscriptions=True)
            self.assertEqual(push.mobile_evidence.public_posts(c, self.day, KEY), [])
            self.assertEqual({p["source"] for p in selected()}, {name, "材料快讯"})
            self.assertNotIn(url, str(selected()))
            rules["topics"]["paper"]["exclude"] = ["SiC"]
            s.save_rules(c, 1, rules)
            self.assertEqual(selected(), [])
            rules["topics"]["paper"]["exclude"] = []
            s.save_rules(c, 1, rules)
            c.execute("DELETE FROM personal_wx_rss")
            self.assertEqual([p["source"] for p in selected()], [name])
            c.execute("INSERT INTO evidence SELECT doc,1,'manual:1',payload,created FROM evidence WHERE source=?",
                      ("wx:" + feed,))
            self.assertEqual(selected(), [])

    async def test_wake_after_journal_refresh_syncs_missing_subscriptions_before_digest(self):
        at = self.at - dt.timedelta(minutes=4)
        stamp = self.day + "T07:32:00+08:00"
        with s.db() as c:
            c.executemany("INSERT INTO health VALUES(?,?,?,0,NULL)", [(code, stamp, stamp) for code in s.SOURCES])
            for n, (feed, name) in enumerate(research_wechat.NAMES.items()):
                c.execute("INSERT INTO wx_subs(uid,feed,name,topic,success) VALUES(1,?,?,'paper',?)",
                          (feed, name, stamp if n else None))
        with (patch("labbrief.store.now", return_value=at), patch.object(wxfeeds, "fetch_feed", return_value=[
                dict(type="clue", title="SiC 进展", url="https://mp.weixin.qq.com/s/" + "z"*22)
        ]) as fetch):
            await delivery.resume_demo(at)
            await delivery.resume_demo(at + dt.timedelta(minutes=1))
        fetch.assert_called_once_with("scholar-friends-index", None)
        self.https.assert_not_called()

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_public_supplement_never_enters_model_or_separate_message(self, prefs):
        self.issue_with_posts()
        with (patch.object(push, "_posts_enabled", return_value=True),
              patch.object(push.mobile_review, "_deepseek", return_value="{}") as model):
            push.auto_daily(self.day)
            push.auto_daily(self.day)
        self.conn.request.assert_called_once()
        model.assert_called_once()
        self.assertEqual(len(json.loads(model.call_args.args[1])), 1)
        self.assertNotIn("热传导研究", model.call_args.args[1])
        title, body = self.form()
        self.assertIn("推文 2 篇", title)
        self.assertIn("公众号精选", body)
        self.assertIn("材料科学与工程", body)
        self.assertIn("热传导研究 1", body)
        self.assertEqual(body.count("https://mp.weixin.qq.com/"), 2)
        for text in ("热传导研究 3", "不发送的摘录", "scene=", KEY):
            self.assertNotIn(text, body)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_no_public_supplement_without_separate_permission(self, prefs):
        self.issue_with_posts()
        push.auto_daily(self.day)
        self.assertNotIn("公众号精选", self.form()[1])

    @patch("mobile_push._preferences", return_value=(KEY, True, "digest"))
    def test_public_posts_recheck_mixed_ownership_filter_and_changed_source(self, prefs):
        self.issue_with_posts()
        def hide_and_merge():
            with s.db() as c:
                c.execute("INSERT INTO wx_marks(uid,doc,hide) VALUES(1,2,1)")
                c.execute("INSERT INTO evidence SELECT doc,1,'manual',payload,created FROM evidence WHERE doc=3")
        self.conn.connect.side_effect = hide_and_merge
        with patch.object(push, "_posts_enabled", return_value=True):
            push.auto_daily(self.day)
        self.assertNotIn("公众号精选", self.form()[1])
        self.assertIn("SiC transport", self.form()[1])
        with s.db() as c:
            c.execute("DELETE FROM wx_marks")
            c.execute("UPDATE evidence SET payload=json_set(payload,'$.title','changed') WHERE doc=2")
            self.assertEqual(push.mobile_evidence.public_posts(c, self.day, KEY), [])

    def test_long_paper_digest_kept_when_supplement_cannot_fit(self):
        original = "x" * (mobile_digest.MAX_BYTES - 1)
        post = dict(title="界面热导", source="材料人", date=self.day, link="https://mp.weixin.qq.com/s/" + "1"*22)
        self.assertEqual(mobile_digest.append_posts(original, [post]), (original, 0))

    @patch("mobile_push._preferences", return_value=(KEY, True, "digest"))
    def test_digest_shows_original_evidence_and_no_private_overlay(self, prefs):
        self.issue()
        with patch("labbrief.notifications.mobile_review.review") as review:
            push.push_today()
            review.assert_not_called()
        title, body = self.form()
        self.assertIn("5 篇", title)
        for text in ("重点读 2 篇", "快速看 3 篇", "Test Letters", "Public Author 等", "2025",
                     "摘要节选", "12% at 300 K", "仅题录", "对照阅读", "界面热导"):
            self.assertIn(text, body)
        for text in ("Private", "Hidden", "AI 解读"):
            self.assertNotIn(text, body)
        self.assertEqual(body.count("https://doi.org/"), 5)
        self.assertEqual(body.count("摘要节选"), 4)
        self.assertIn(r"\[test\]", body)

    def test_local_topics_prefer_specific_evidence_and_distinguish_conductance_and_resistance(self):
        paper = dict(title="Phonon transport across bonded layers", tags=["分子动力学", "传热"],
                     abstract="We measure the thermal boundary resistance of these layers.")
        first = mobile_digest._topics(paper)
        second = mobile_digest._topics(dict(paper, abstract="We find a higher interfacial thermal conductance."))
        self.assertEqual((first[0], second[0]), ("界面热阻", "界面热导"))
        self.assertNotIn("界面热导", first)
        self.assertNotIn("界面热阻", second)
        self.assertIn("界面热阻", mobile_digest._comparison([first, second]))
        self.assertNotIn("界面热阻", mobile_digest._topics(dict(paper, abstract="")))

    @patch("mobile_push._preferences", return_value=(KEY, True, "review"))
    def test_reviewed_daily_contains_grounded_findings_and_sends_once(self, prefs):
        ids = self.issue()
        reply = s.pack(dict(
            overview="关注界面温度。", question="实验条件是否一致？",
            papers={"1": dict(heading="界面热导测试", method="进行测量。",
                              result="在 300 K 下提高 12%。",
                              evidence="We found an increase of 12% at 300 K.", takeaway="核对测温范围。"),
                    "2": dict(heading="第二篇热导测试", result="提高 95%。",
                              evidence="We found an increase of 12% at 300 K.")},
        ))
        with (patch("labbrief.llm.load_config", return_value={"model": "mock"}), patch("labbrief.llm.configured", return_value=True),
              patch("labbrief.llm.chat", return_value=reply) as chat):
            push.auto_daily(self.day)
            with self.assertRaisesRegex(ValueError, "已经尝试"):
                push.push_today()
            chat.assert_called_once()
            sent = chat.call_args.args[2]
            self.assertNotIn("Public Author", sent)
            self.assertNotIn("Private", sent)
            self.assertNotIn(KEY, sent)
        self.assertEqual(self.conn.request.call_count, 1)
        body = self.form()[1]
        for text in ("今日观察", "进行测量", "核对测温范围", "界面热导测试", "AI 解读",
                     "关键结果", "300 K 下提高 12%", "值得追问", "仅题录", "摘要节选"):
            self.assertIn(text, body)
        self.assertNotIn("95%", body)
        self.assertEqual(body.count("https://doi.org/"), len(ids))

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_topic_search_guide_omits_private_keywords_and_legacy_materials_advice(self, prefs):
        with s.db() as c:
            rules = s.rules(c, 1)
            rules["topics"]["paper"]["any"] = ["urban mobility", "PRIVATE_TERM"]
            s.save_rules(c, 1, rules)
            doc = s.put(c, dict(PAPER, title="Urban mobility and bicycle commuting", date=self.day,
                                source="OpenAlex"), 0, "openalex")
            editions.record(c, 1, "daily", self.at, [s.visible(c, 1)[doc]], "scheduled")
            push.queue_daily(c, self.day)
        with patch.object(push.mobile_review, "_deepseek", return_value="{}") as model:
            push.auto_daily(self.day)
            push.auto_daily(self.day)
            model.assert_called_once()
        prompt, content = model.call_args.args
        self.assertIn("bicycle commuting", content)
        for text in (KEY, "PRIVATE_TERM", "Si/4H-SiC", "GPUMD", "TCAD", "界面热导"):
            self.assertNotIn(text, prompt + content)
        self.conn.request.assert_called_once()
        self.assertIn("bicycle commuting", self.form()[1])

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_legacy_deepseek_sends_only_public_material_and_category_descriptions_once(self, prefs):
        self.issue()
        with s.db() as c:
            c.execute("DELETE FROM switches WHERE code='topic_search'")
            rules = s.rules(c, 1)
            rules["topics"]["paper"]["any"] = ["Si-on-SiC", "GPUMD", "TCAD", "PRIVATE_TERM", "界面热导"]
            s.save_rules(c, 1, rules)
        row = dict(heading="界面热导测试", method="进行测量。",
                   abstract_zh="进行了测量，在 300 K 下提高 12%。",
                   evidence="We found an increase of 12% at 300 K.",
                   innovation="发现界面热导提高。", relevance="建议精读，结合 Si/4H-SiC 核对条件。")
        result = s.pack({"papers": {str(i): row for i in range(1, 6)}})
        with (patch("labbrief.notifications.mobile_review._deepseek", return_value=result) as model,
              patch("labbrief.llm.chat") as general):
            push.auto_daily(self.day)
            push.auto_daily(self.day)
            model.assert_called_once()
            general.assert_not_called()
        prompt, content = model.call_args.args
        for text in ("Si/4H-SiC", "GPUMD", "TCAD"):
            self.assertIn(text, prompt)
        for text in (KEY, "Public Author", "Private", "Hidden", "PRIVATE_TERM", "Test Letters", "10.1234"):
            self.assertNotIn(text, prompt + content)
        payload = json.loads(content)
        self.assertEqual(len(payload), 5)
        self.assertTrue(all(set(p) == {"title", "abstract"} for p in payload.values()))
        self.assertFalse(payload["3"]["abstract"])
        self.conn.request.assert_called_once()
        body = self.form()[1]
        self.assertEqual(body.count("界面热导测试"), 5)
        for label in ("摘要译文", "主要研究", "创新点", "参考价值"):
            self.assertEqual(body.count(label), 4)
        self.assertIn("仅题录", body)

    def test_library_prefers_complete_matching_daily_and_ignores_changed_metadata(self):
        doc, = self.issue(1)
        with s.db() as c:
            docs = s.visible(c, 1)
            papers = push._library_papers(c, docs.values())
            note = {"heading": "热导测量", "abstract_zh": "我们进行了测量。"}
            push.daily_guides.save(c, "2026-01-02", papers, {doc: note})
            push.daily_guides.save(c, "2026-01-03", papers, {doc: {"heading": "简短译题"}})
            push.library_guides(c, docs)
            self.assertEqual(docs[doc]["libraryGuide"]["abstract_zh"], note["abstract_zh"])
            self.assertNotIn("canTranslateLibrary", docs[doc])
            c.execute("UPDATE evidence SET payload=json_set(payload,'$.excerpt','New abstract')")
            changed = s.visible(c, 1)
            push.library_guides(c, changed)
            self.assertNotIn("libraryGuide", changed[doc])
            self.assertTrue(changed[doc]["canTranslateLibrary"])

    def test_library_rechecks_changes_and_excludes_private_and_dismissed(self):
        first, second, third, fourth, fifth = self.issue(5)
        with s.db() as c:
            c.execute("UPDATE evidence SET owner=1 WHERE doc=?", (third,))
            c.execute("INSERT INTO evidence SELECT doc,1,'ris',payload,created FROM evidence WHERE doc=?", (fourth,))
            s.mark_reading(c, 1, fifth, "dismiss")
        def changed(papers, **kwargs):
            self.assertEqual([p["id"] for p in papers], [first, second])
            with self.assertRaises(ValueError):
                push.translate_library([first])
            with s.db() as c:
                s.mark_reading(c, 1, first, "dismiss")
            return {"papers": {i: {"heading": "有效译题"} for i in (first, second, third)}}
        with patch.object(push.mobile_review, "review", side_effect=changed) as model:
            for doc in (third, fourth, fifth):
                with self.assertRaises(ValueError):
                    push.translate_library([first, doc])
            model.assert_not_called()
            result = push.translate_library([first, second])
            self.assertEqual(set(result["guides"]), {second})
            self.assertEqual(result["remaining"], [second])
        with s.db() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT doc FROM library_guides")], [second])
        self.https.assert_not_called()

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_library_reused_in_daily_without_rebilling(self, prefs):
        first, second = self.issue(2)
        response = {"papers": {doc: {"heading": "热导测量", "abstract_zh": "实验测量。"}
                                for doc in (first, second)}}
        with patch.object(push.mobile_review, "review", return_value=response) as model:
            push.translate_library([first, second])
            self.https.assert_not_called()
            with s.db() as c:
                self.assertEqual(push.desktop_edition(c, 1, self.day, "daily")["entries"][0]["guide"]["heading"],
                                 "热导测量")
            push.auto_daily(self.day)
            model.assert_called_once()
            self.assertIn("实验测量。", self.form()[1])

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_desktop_keeps_a_reading_copy_after_delivery_and_read(self, prefs):
        first, second = self.issue(2)
        with s.db() as c:
            original = c.execute("SELECT entries FROM editions").fetchone()[0]
            self.assertTrue(push.desktop_edition(c, 1, self.day, "daily")["guidePending"])
        def review(papers, **kwargs):
            with s.db() as c:
                self.assertTrue(push.desktop_edition(c, 1, self.day, "daily")["guidePending"])
                with self.assertRaises(ValueError):
                    push.translate_edition(self.day)
            return {"papers": {p["id"]: {"heading": "界面热导", "abstract_zh": "测量热导。"} for p in papers}}
        with patch.object(push.mobile_review, "review", side_effect=review) as model:
            push.auto_daily(self.day)
            s.init()
            with s.db() as c:
                self.assertIsNone(c.execute("SELECT cache FROM mobile_outbox").fetchone()[0])
                self.assertEqual(c.execute("SELECT entries FROM editions").fetchone()[0], original)
                s.mark_reading(c, 1, first, "read")
                s.mark_reading(c, 1, second, "dismiss")
                issue = push.desktop_edition(c, 1, self.day, "daily")
                self.assertFalse(issue["guidePending"] or issue["canTranslate"])
                self.assertEqual(issue["entries"][0]["guide"]["heading"], "界面热导")
                self.assertNotIn("guide", issue["entries"][1])
                self.assertNotIn("guide", editions.read(c, 1, self.day, "daily")["entries"][0])
            push.translate_edition(self.day)
            model.assert_called_once()
        self.conn.request.assert_called_once()

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_desktop_fills_only_missing_abstracts_and_mobile_reuses_notes(self, prefs):
        first, second, third = self.issue(3)
        def review(papers, **kwargs):
            return {"papers": {p["id"]: {"heading": "热导测量", **(
                {"abstract_zh": "热导测量。"} if p["abstract"] and p["id"] != second else {}
            )} for p in papers}}
        with patch.object(push.mobile_review, "review", side_effect=review) as model:
            push.translate_edition(self.day)
            self.assertEqual(len(model.call_args.args[0]), 3)
            self.https.assert_not_called()
        with patch.object(push.mobile_review, "review", return_value={
            "papers": {second: {"heading": "热导测量", "abstract_zh": "补充摘要。"}}
        }) as model:
            push.translate_edition(self.day)
            self.assertEqual([p["id"] for p in model.call_args.args[0]], [second])
            push.translate_edition(self.day)
            self.https.assert_not_called()
            push.auto_daily(self.day)
            model.assert_called_once()
            self.assertIn("补充摘要", self.form()[1])
            with s.db() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM daily_guides").fetchone()[0], 3)
                c.execute("UPDATE evidence SET payload=json_set(payload,'$.excerpt','New abstract') WHERE doc=?", (first,))
                rows = push.desktop_edition(c, 1, self.day, "daily")["entries"]
                self.assertNotIn("guide", rows[0])
                self.assertEqual(rows[1]["guide"]["abstract_zh"], "补充摘要。")
                self.assertEqual(rows[2]["guide"], {"heading": "热导测量", "original": ""})

    @patch("mobile_push._preferences", return_value=("", False, "links"))
    def test_desktop_rechecks_eligibility_and_recovers_from_failure(self, prefs):
        first, second, third = self.issue(3)
        with s.db() as c:
            s.mark_reading(c, 1, first, "read")
        def changed(papers, **kwargs):
            self.assertEqual([p["id"] for p in papers], [second, third])
            with s.db() as c:
                s.mark_reading(c, 1, second, "dismiss")
            return {"papers": {p["id"]: {"heading": "测量热导"} for p in papers}}
        with patch.object(push.mobile_review, "review", return_value={}):
            with self.assertRaisesRegex(ValueError, "未取得"):
                push.translate_edition(self.day)
        with patch.object(push.mobile_review, "review", side_effect=changed):
            push.translate_edition(self.day)
        with s.db() as c:
            self.assertEqual([r[0] for r in c.execute("SELECT doc FROM daily_guides")], [third])
            self.assertFalse(push.desktop_edition(c, 1, self.day, "daily")["guidePending"])
            for table in ("mobile_outbox", "mobile_push_history"):
                self.assertIsNone(c.execute(f"SELECT 1 FROM {table}").fetchone())
        self.https.assert_not_called()

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_unavailable_account_falls_back_to_local_digest(self, prefs):
        self.issue()
        with (patch("labbrief.notifications.mobile_review._deepseek", side_effect=OSError("private error")) as model,
              patch("labbrief.llm.chat") as general):
            push.push_today()
            model.assert_called_once()
            general.assert_not_called()
        body = self.form()[1]
        self.assertIn("本地导读", body)
        self.assertIn("摘要节选", body)
        self.assertNotIn("private error", body)
        self.assertEqual(body.count("https://doi.org/"), 5)

    def test_harness_failure_logs_only_the_stage_timing_and_http_status(self):
        import subprocess
        from labbrief.notifications import mobile_review

        stderr = "LBDS response 124 200\n" + KEY + "\nLBDS request 50 0 " + KEY
        for exc in (subprocess.TimeoutExpired("node", 120, stderr=stderr.encode()),
                    subprocess.CalledProcessError(1, "node", stderr=stderr)):
            with (patch("shutil.which", return_value="node.exe"), patch("subprocess.run", side_effect=exc),
                  self.assertLogs("uvicorn.error", "WARNING") as logs, self.assertRaises(type(exc))):
                mobile_review._deepseek("编辑", "摘要")
            self.assertIn("('response', '124', '200')", str(logs.output))
            self.assertNotIn(KEY, str(logs.output))
            self.assertNotIn("request", str(logs.output))

    def test_harness_uses_stdin_and_an_isolated_environment(self):
        from labbrief.notifications import mobile_review
        with (patch.dict(os.environ, TEST_TOKEN=KEY, NODE_OPTIONS="unsafe"),
              patch("shutil.which", return_value="node.exe"), patch("subprocess.run") as run):
            run.return_value.stdout = "{}"
            self.assertEqual(mobile_review._deepseek("编辑", "摘要"), "{}")
        args, kwargs = run.call_args
        self.assertNotIn("摘要", str(args))
        self.assertEqual(json.loads(kwargs["input"]), {"system": "编辑", "content": "摘要"})
        self.assertNotIn("TEST_TOKEN", kwargs["env"])
        self.assertNotIn("NODE_OPTIONS", kwargs["env"])
        self.assertEqual(kwargs["timeout"], 120)

    @patch("mobile_push._preferences", return_value=(KEY, True, "review"))
    def test_model_failure_falls_back_without_retrying_or_disclosing_errors(self, prefs):
        self.issue()
        with (patch("labbrief.llm.load_config", return_value={"model": "mock"}), patch("labbrief.llm.configured", return_value=True),
              patch("labbrief.llm.chat", side_effect=TimeoutError("private error")) as chat):
            push.push_today()
            chat.assert_called_once()
        body = self.form()[1]
        self.assertIn("本地导读", body)
        self.assertIn("摘要节选", body)
        self.assertNotIn("private error", body)
        self.assertNotIn("AI 解读", body)

    def test_local_fast_read_prefers_complete_finding_to_a_truncated_introduction(self):
        intro = "How to characterize this interface remains an open question. "
        result = ("Measurements show that annealing increased conductance by 14% at 300 K "
                  "compared with the reference interface under the same temperature and pressure.")
        self.assertGreater(len(result), 130)
        self.assertEqual(mobile_digest._excerpt(intro + result, False), result)
        self.assertEqual(mobile_digest._excerpt("氧化层对传热的影响尚不清楚。计算结果表明热导提高了百分之五。", True),
                         "计算结果表明热导提高了百分之五。")

    @patch("mobile_push._preferences", return_value=(KEY, True, "review"))
    def test_recheck_dismissal_after_model_without_holding_a_write_lock(self, prefs):
        ids = self.issue(2)

        def review(papers):
            with s.db() as c:
                c.execute("PRAGMA busy_timeout=0")
                s.mark_reading(c, 1, ids[0], "dismiss")
            return {"overview": "不应推送的解读", "papers": {ids[0]: {"heading": "旧标题"}}}

        with patch("labbrief.notifications.mobile_review.review", side_effect=review):
            push.push_today()
        body = self.form()[1]
        self.assertNotIn("news1", body)
        self.assertNotIn("不应推送", body)
        self.assertIn("news2", body)

    @patch("mobile_push._preferences", return_value=(KEY, True, "review"))
    def test_mode_change_during_review_cancels_without_claim(self, prefs):
        self.issue()

        def change_mode(papers):
            prefs.return_value = (KEY, True, "links")
            return {}

        with patch("labbrief.notifications.mobile_review.review", side_effect=change_mode):
            with self.assertRaisesRegex(ValueError, "配置已改变"):
                push.push_today()
        self.conn.request.assert_not_called()
        push.push_today()
        self.assertNotIn("摘要节选", self.form()[1])

    @patch("mobile_push._preferences", return_value=(KEY, True, "digest"))
    def test_utf8_budget_keeps_references_and_count_consistent(self, prefs):
        with s.db() as c:
            for i in range(30):
                s.put(c, dict(PAPER, title=f"{i} " + "研" * 695, doi=f"10.1234/test{i}"), 0, "openalex")
            editions.record(c, 1, "daily", self.at, list(s.visible(c, 1).values()), "web")
        push.push_today()
        title, body = self.form()
        count = body.count("(https://doi.org/")
        self.assertTrue(2 < count < 30)
        self.assertLessEqual(len(body.encode()), 32768)
        self.assertIn(f" {count} 篇", title)
        self.assertEqual(count, body.count("仅题录"))
        self.assertEqual(self.conn.request.call_count, 1)

    async def test_no_default_send_or_plaintext_fallback(self):
        self.assertEqual(push.public_config(), EMPTY)
        for action in (push.test, push.push_today):
            with self.assertRaises(ValueError):
                action()
        for personal in (False, True):
            with (
                patch.object(s, "PERSONAL", personal),
                patch("labbrief.config_storage._protected", return_value=False),
            ):
                with self.assertRaises(ValueError):
                    push.configure(KEY, True)
                self.assertEqual(push.public_config(), EMPTY)
        self.assertFalse((s.DATA / "mobile_push").exists())
        with s.db() as c:
            s.put(c, PAPER, 0, "openalex")
        await delivery.tick(self.at, AsyncMock())
        with patch("mobile_push._preferences", return_value=(KEY, True, "links")):
            delivery.catch_up(self.at + dt.timedelta(hours=1))
        self.https.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_key_roundtrip_testing_and_clear(self):
        for invalid in ("", "sctp999twrong", KEY + "/extra", KEY + "?key=x", KEY + "\r\nHeader"):
            with self.assertRaises(ValueError) as error:
                push.configure(invalid, True)
            self.assertNotIn(KEY, str(error.exception))
        with patch.dict(sys.modules, {"win32crypt": None}), self.assertRaises(ValueError):
            push.configure(KEY, True)
        saved = push.configure(KEY, True)
        self.assertEqual(saved, {"configured": True, "enabled": True, "last": None, "format": "links",
                                 "wechatPosts": False, "wechatSubscriptions": False, "wechatGuides": False})
        path = config_storage.user_path("mobile_push", 1)
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertNotIn(KEY.encode(), path.read_bytes())
        self.assertFalse(push.configure("", False)["enabled"])
        with s.db() as c:
            s.put(c, PAPER, 0, "openalex")
        delivery.catch_up(self.at + dt.timedelta(hours=1))
        with self.assertRaisesRegex(ValueError, "启用"):
            push.push_today()
        self.https.assert_not_called()
        self.assertEqual(push.test()["last"]["state"], "accepted")
        self.assertEqual(self.form(), ("研讯 · 推送测试", "微信服务号推送测试。"))
        self.assertTrue(push.configure("", True)["enabled"])
        self.assertEqual(push.push_today()["last"]["state"], "accepted")
        self.assertEqual(push.clear(), EMPTY)
        self.assertFalse(path.exists())
        self.assertNotIn(KEY.encode(), s.DB.read_bytes())
        push.configure(KEY, True)
        with self.assertRaisesRegex(ValueError, "已经尝试"):
            push.push_today()
        self.assertEqual(self.conn.request.call_count, 2)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_only_public_original_titles_and_verified_references(self, _settings):
        with self.assertRaisesRegex(ValueError, "还没有生成"):
            push.push_today()
        with s.db() as c:
            s.put(c, dict(PAPER, url="http://localhost/?private=1"), 0, "openalex")
            preprint = dict(type="paper", title="Phonons", url="https://arxiv.org/abs/2601.12345")
            s.put(c, preprint, 0, "arxiv")
            s.put(c, dict(type="paper", title="Private search", doi="10.1234/hidden"), 1, "websearch")
            s.put(c, dict(type="paper", title="Internal", url="https://127.0.0.1/read"), 0, "openalex")
            s.put(c, dict(preprint, title="Hidden query", url=preprint["url"] + "?x=1"), 0, "arxiv")
            s.put(c, dict(type="paper", title="Shared", doi="10.1234/manual"), 0, "manual:1")
            s.put(c, dict(type="paper", title="Link http://localhost", doi="10.1234/bad"), 0, "openalex")
            s.put(c, dict(type="paper", title="Secret", doi=f"10.1234/{KEY}"), 0, "openalex")
            entries = [
                dict(item, summary="Private", headline="AI title", reason="Interest", actions=["Star"])
                for item in s.visible(c, 1).values()
            ]
            entries.extend([dict(item, private=False) for item in entries if item["private"]])
            entries.append(dict(entries[0], private=False, title="Unverified snapshot title"))
            entries.append(dict(entries[0], private=True))
            editions.record(c, 1, "daily", self.at, entries, "web")
        result = push.push_today()
        self.assertEqual(result["last"]["date"], self.day)
        self.assertEqual(result["last"]["state"], "accepted")
        title, body = self.form()
        self.assertIn(self.day, title)
        self.assertEqual(
            body,
            "- SiC transport  \n  <https://doi.org/10.1234/paper>\n\n"
            "- Phonons  \n  <https://arxiv.org/abs/2601.12345>",
        )
        with self.assertRaisesRegex(ValueError, "已经尝试"):
            push.push_today()
        self.conn.request.assert_called_once()

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_dismissed_after_morning_issue_is_omitted_from_new_push(self, _settings):
        with s.db() as c:
            doc = s.put(c, PAPER, 0, "openalex")
            other = s.put(c, dict(type="paper", title="Phonons", doi="10.1234/phonons"), 0, "openalex")
            editions.record(c, 1, "daily", self.at, list(s.visible(c, 1).values()), "web")
            s.mark_reading(c, 1, doc, "dismiss")
            s.mark_reading(c, 1, other, "dismiss")
            with self.assertRaisesRegex(ValueError, "没有"):
                push._papers(c, self.day, KEY)
            s.mark_reading(c, 1, other, "restore")
            self.assertEqual(len(editions.read(c, 1, self.day, "daily")["entries"]), 2)
        push.push_today()
        self.assertEqual(self.form()[1], "- Phonons  \n  <https://doi.org/10.1234/phonons>")

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_large_digest_keeps_whole_references_in_one_message(self, _settings):
        with s.db() as c:
            for i in range(30):
                s.put(c, dict(PAPER, title=f"{i} " + "研" * 690, doi=f"10.1234/paper{i}"), 0, "openalex")
            editions.record(c, 1, "daily", self.at, list(s.visible(c, 1).values()), "web")
        push.push_today()
        body = self.form()[1]
        count = body.count("- ")
        self.assertLessEqual(len(body.encode()), 32 * 1024)
        self.assertTrue(1 < count < 30)
        self.assertEqual(count, body.count("<https://doi.org/"))
        self.assertTrue(body.endswith(">"))
        self.conn.request.assert_called_once()

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_reconnect_before_daily_post_keeps_one_claim_and_one_request(self, prefs):
        self.issue(1)
        first, second = MagicMock(), MagicMock()
        first.connect.side_effect = socket.gaierror(KEY)
        second.connect.side_effect = TimeoutError(KEY)
        self.https.side_effect = [first, second, self.conn]
        with patch("mobile_push.sleep") as wait:
            push.auto_daily(self.day)
            push.auto_daily(self.day)
        self.assertEqual(wait.call_args_list, [call(2), call(8)])
        self.assertEqual(self.https.call_count, 3)
        for failed in (first, second):
            failed.request.assert_not_called()
            failed.close.assert_called_once()
        self.conn.connect.assert_called_once()
        self.conn.request.assert_called_once()
        self.assertIn(self.day, self.form()[0])
        with s.db() as c:
            claims = c.execute("SELECT date, daily, state FROM mobile_push_history").fetchall()
        self.assertEqual([tuple(row) for row in claims], [(self.day, 1, "accepted")])

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_connect_exhaustion_without_post_allows_retry_but_test_never_resends_daily(self, prefs):
        self.issue(1)
        self.conn.connect.side_effect = ConnectionResetError(KEY)
        with patch("mobile_push.sleep") as wait:
            push.auto_daily(self.day)
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(self.conn.connect.call_count, 3)
        self.conn.request.assert_not_called()
        last = push.public_config()["last"]
        self.assertEqual(last["state"], "pending")
        self.assertIn("未发出", last["message"])
        self.assertNotIn(KEY, str(last))
        self.conn.connect.side_effect = None
        self.assertEqual(push.test()["last"]["state"], "accepted")
        push.auto_daily(self.day)
        self.conn.request.assert_called_once()
        self.assertIn("推送测试", self.form()[0])
        push.push_today()
        with self.assertRaisesRegex(ValueError, "已经尝试"):
            push.push_today()
        self.assertEqual(self.conn.request.call_count, 2)

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_deferred_retry_reuses_translation_after_restart(self, prefs):
        self.issue(1)
        self.conn.connect.side_effect = [OSError(), OSError(), OSError(), None]
        reply = s.pack(dict(papers={"1": dict(heading="界面热导", abstract_zh="进行了测量，300 K 下提高 12%。")}))
        with patch("mobile_push.sleep"), patch.object(push.mobile_review, "_deepseek", return_value=reply) as model:
            push.auto_daily(self.day)
            s.init()
            s.now.return_value = self.at + dt.timedelta(minutes=14)
            delivery.catch_up()
            self.conn.request.assert_not_called()
            s.now.return_value = self.at + dt.timedelta(minutes=15)
            delivery.catch_up()
            delivery.catch_up()
            model.assert_called_once()
            self.conn.request.assert_called_once()
        self.assertIn("界面热导", self.form()[1])
        with s.db() as c:
            self.assertIsNone(c.execute("SELECT cache FROM mobile_outbox").fetchone()[0])
        self.assertNotIn(KEY.encode(), s.DB.read_bytes())

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    async def test_interrupted_review_recovers_on_restart_without_rebilling(self, prefs):
        with s.db() as c:
            s.put(c, PAPER, 0, "openalex")
        with patch.object(push.mobile_review, "review", side_effect=RuntimeError("interrupted")) as model:
            await delivery.tick(self.at, AsyncMock())
            self.conn.request.assert_not_called()
            s.init()
            delivery.catch_up(self.at + dt.timedelta(minutes=3))
            model.assert_called_once()
        self.conn.request.assert_called_once()
        self.assertIn(PAPER["title"], self.form()[1])

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_recheck_during_reconnect_preserves_other_translations(self, prefs):
        ids = self.issue(2)
        def dismiss(_):
            with s.db() as c:
                s.mark_reading(c, 1, ids[0], "dismiss")
        self.conn.connect.side_effect = [TimeoutError(), None]
        notes = {doc: {"heading": f"译题{doc}"} for doc in ids}
        with patch("mobile_push.sleep", side_effect=dismiss), patch.object(
            push.mobile_review, "review", return_value={"papers": notes}
        ):
            push.push_today()
        self.assertNotIn("news1", self.form()[1])
        self.assertNotIn(notes[ids[0]]["heading"], self.form()[1])
        self.assertIn(notes[ids[1]]["heading"], self.form()[1])
        self.conn.request.assert_called_once()

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_recheck_during_model_preserves_unaffected_notes(self, prefs):
        ids = self.issue(2)
        def review(*args, **kwargs):
            with s.db() as c:
                s.mark_reading(c, 1, ids[0], "dismiss")
            return {"papers": {ids[0]: {"heading": "已排除"}, ids[1]: {"heading": "界面热导"}}}
        with patch.object(push.mobile_review, "review", side_effect=review):
            push.push_today()
        self.assertNotIn("已排除", self.form()[1])
        self.assertIn("界面热导", self.form()[1])

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_retry_slots_are_bounded_and_never_cross_a_day(self, prefs):
        self.issue(1)
        self.conn.connect.side_effect = ConnectionResetError()
        with patch("mobile_push.sleep"):
            for minute, expected in ((0, 3), (10, 3), (15, 6), (30, 9), (60, 12), (90, 12), (1440, 12)):
                s.now.return_value = self.at + dt.timedelta(minutes=minute)
                push.resume_pending(s.now())
                self.assertEqual(self.conn.connect.call_count, expected)
        self.conn.request.assert_not_called()

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_cancelled_daily_or_excluded_papers_cannot_revive_on_restart(self, prefs):
        doc, = self.issue(1)
        with s.db() as c:
            s.mark_reading(c, 1, doc, "dismiss")
        push.resume_pending(self.at)
        with s.db() as c:
            s.mark_reading(c, 1, doc, "restore")
        push.resume_pending(self.at)
        self.https.assert_not_called()
        self.assertNotIn("正在准备", push.public_config()["dailyStatus"]["message"])

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_paused_paper_topic_prevents_submission_on_reconnect(self, prefs):
        self.issue(1)
        def disable():
            with s.db() as c:
                rules = s.rules(c, 1)
                rules["topics"]["paper"]["enabled"] = False
                s.save_rules(c, 1, rules)
        self.conn.connect.side_effect = disable
        push.auto_daily(self.day)
        self.conn.request.assert_not_called()

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_new_filter_before_model_and_during_connection_keeps_original_archive(self, prefs):
        self.issue(3)

        def change_rule(skip):
            with s.db() as c:
                rules = s.rules(c, 1)
                rules["topics"]["paper"]["exclude"] = skip
                s.save_rules(c, 1, rules)

        change_rule(["[test] 3"])
        self.conn.connect.side_effect = lambda: change_rule(["[test] 3", "[test] 2"])
        with patch.object(push.mobile_review, "_deepseek", return_value="{}") as model:
            push.auto_daily(self.day)
        self.assertEqual(len(json.loads(model.call_args.args[1])), 2)
        body = self.form()[1]
        self.assertIn("news1", body)
        self.assertNotIn("news2", body)
        self.assertNotIn("news3", body)
        with s.db() as c:
            self.assertEqual(len(editions.read(c, 1, self.day, "daily")["entries"]), 3)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_paused_public_feed_and_updated_required_words_stop_automatic_send(self, prefs):
        self.issue(1)
        with s.db() as c:
            rules = s.rules(c, 1)
            rules["topics"]["paper"]["must"] = ["quantum optics"]
            s.save_rules(c, 1, rules)
            with self.assertRaises(ValueError):
                push._papers(c, self.day, KEY, automatic=True)
            rules["topics"]["paper"].update(must=[], any=["界面热导"])
            s.save_rules(c, 1, rules)
            self.assertEqual(len(push._papers(c, self.day, KEY, automatic=True)), 1)

        def unsubscribe():
            with s.db() as c:
                c.execute("UPDATE switches SET enabled=0 WHERE code='openalex'")
        self.conn.connect.side_effect = unsubscribe
        push.auto_daily(self.day)
        self.conn.request.assert_not_called()
        with s.db() as c:
            self.assertIsNone(c.execute("SELECT 1 FROM mobile_push_history").fetchone())

    def github_update(self):
        event = dict(repo="owner/project", url="https://github.com/owner/project/releases/tag/v1",
                     kind="release", title="v1", date=self.day, detail="Feature updates")
        with s.db() as c:
            github_digest.configure(c, weekly=False, repos=[event["repo"]], mobile=True)
            c.execute("INSERT INTO github_cache VALUES(?,?,?,?,'')",
                      (event["repo"], s.stamp(), s.stamp(), s.pack([event])))

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    async def test_github_without_papers_waits_until_due_and_allows_late_desktop_edition(self, prefs):
        self.github_update()
        before = self.at - dt.timedelta(minutes=1)
        with patch.object(push.mobile_review, "_deepseek") as model:
            await delivery.tick(before)
            delivery.catch_up(before)
            self.https.assert_not_called()
            await delivery.tick(self.at)
            await delivery.tick(self.at)
            model.assert_not_called()
        title, body = self.form()
        self.assertIn("GitHub 1 项", title)
        self.assertIn("owner/project", body)
        self.assertNotIn("论文", body)
        with s.db() as c:
            self.assertFalse(editions.recorded(c, 1, self.day, "daily"))
            self.assertEqual(c.execute("SELECT count(*) FROM github_sent").fetchone()[0], 1)
            s.put(c, PAPER, 0, "openalex")
        delivery.catch_up(self.at + dt.timedelta(minutes=15))
        with s.db() as c:
            self.assertTrue(editions.recorded(c, 1, self.day, "daily"))
        self.conn.request.assert_called_once()

    @patch("mobile_push._preferences", return_value=(KEY, True, "deepseek"))
    def test_github_appended_only_once_after_model_and_under_same_claim(self, prefs):
        self.github_update()
        self.issue(2)
        with patch.object(push.mobile_review, "_deepseek", return_value="{}") as model:
            push.auto_daily(self.day)
            push.auto_daily(self.day)
        self.assertNotIn("owner/project", str(model.call_args))
        self.conn.request.assert_called_once()
        title, body = self.form()
        self.assertIn("GitHub 1 项", title)
        self.assertEqual(body.count("https://github.com"), 1)
        self.assertEqual(body.count("https://doi.org"), 2)
        self.assertIn("GitHub 1 项", push.public_config()["dailyStatus"]["message"])

    def github_weekly(self):
        self.at = s.now.return_value = dt.datetime(2027, 1, 4, 8, tzinfo=s.CN)  # Monday
        self.day = self.at.date().isoformat()
        model = patch.object(push.mobile_review, "_deepseek", side_effect=AssertionError("offline"))
        self.addCleanup(model.stop)
        self.addCleanup(model.start().assert_not_called)
        weekly = [dict(repo=f"team/project{n}", url=f"https://github.com/team/project{n}",
                       kind="weekly", title="本周新增 500 星", date=self.day, detail="Open source tools",
                       language="Python", intro=f"项目{n}可将会议记录整理成行动清单。", audience="需要跟踪进度的团队")
                  for n in range(10)]
        with s.db() as c:
            github_digest.configure(c, weekly=True, repos=[], mobile=True, introductions=True)
            c.execute("INSERT INTO github_cache VALUES('weekly',?,?,?,'')",
                      (s.stamp(), s.stamp(), s.pack(weekly)))
        return self.at.replace(minute=10)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_weekly_top_ten_separate_from_five_papers_and_two_posts(self, prefs):
        due = self.github_weekly()
        self.issue(5)
        posts = [dict(title="研究进展", source="公众号", date=self.day, link=f"https://mp.weixin.qq.com/s/{n}")
                 for n in range(2)]
        with (patch.object(push, "_posts_enabled", return_value=True),
              patch.object(push.mobile_evidence, "public_posts", return_value=posts)):
            push.auto_daily(self.day)
            push.auto_daily(self.day)
        self.conn.request.assert_called_once()
        title, body = self.form()
        self.assertLessEqual(len(title), 32)
        self.assertNotIn("GitHub", title)
        self.assertNotIn("github.com", body)
        self.assertEqual(body.count("https://doi.org"), 5)
        self.assertEqual(body.count("https://mp.weixin.qq.com/"), 2)
        s.now.return_value = due
        push.auto_weekly(due)
        self.assertEqual(self.conn.request.call_count, 2)
        title, body = self.form()
        self.assertIn("GitHub", title)
        self.assertLessEqual(len(title), 32)
        self.assertLessEqual(len(body.encode()), mobile_digest.MAX_BYTES)
        self.assertNotIn("doi.org", body)
        self.assertNotIn("mp.weixin.qq.com", body)
        self.assertEqual(body.count("https://github.com/team/"), 10)
        for n in range(10):
            self.assertIn(f"项目{n}可将会议记录整理成行动清单", body)
        with s.db() as c:
            self.assertEqual(github_digest.snapshot(c)["weeklyStatus"]["state"], "accepted")
            self.assertEqual(c.execute("SELECT count(*) FROM mobile_push_history WHERE daily=1").fetchone()[0], 1)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    async def test_weekly_schedule_without_papers_and_no_replay_after_restart(self, prefs):
        due = self.github_weekly()
        with s.db() as c:
            rules = s.rules(c, 1)
            rules["daily"] = rules["topics"]["paper"]["enabled"] = False
            s.save_rules(c, 1, rules)
        s.now.return_value = due - dt.timedelta(minutes=1)
        await delivery.tick(s.now())
        self.https.assert_not_called()
        s.now.return_value = due
        await delivery.tick(due)
        self.conn.request.assert_called_once()
        s.init()
        await delivery.tick(due)
        s.now.return_value = due + dt.timedelta(days=1)
        push.auto_weekly(s.now())
        self.conn.request.assert_called_once()
        with s.db() as c:
            self.assertIsNone(c.execute("SELECT 1 FROM mobile_push_history WHERE daily=1").fetchone())
            self.assertIsNone(c.execute("SELECT 1 FROM mobile_outbox").fetchone())

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_weekly_recognizes_legacy_morning_claim(self, prefs):
        due = self.github_weekly()
        with s.db() as c:
            c.execute("INSERT INTO github_sent VALUES(?,?,?,?)",
                      ("https://github.com/team/old", "team/old", "weekly", self.day))
        s.now.return_value = due
        push.auto_weekly(due)
        self.conn.request.assert_not_called()

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_weekly_requires_enabled_wechat_even_with_cached_projects(self, prefs):
        due = self.github_weekly()
        s.now.return_value = due
        prefs.return_value = (KEY, False, "links")
        push.auto_weekly(due)
        self.https.assert_not_called()

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_weekly_rechecks_opt_in_after_connect(self, prefs):
        due = self.github_weekly()
        s.now.return_value = due

        def disable():
            with s.db() as c:
                github_digest.configure(c, weekly=True, repos=[], mobile=False)

        self.conn.connect.side_effect = disable
        push.auto_weekly(due)
        self.conn.connect.assert_called_once()
        self.conn.request.assert_not_called()
        with s.db() as c:
            self.assertIsNone(c.execute("SELECT 1 FROM github_sent WHERE kind='weekly'").fetchone())

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_weekly_timeout_never_replays_or_exposes_key(self, prefs):
        due = self.github_weekly()
        s.now.return_value = due
        self.conn.getresponse.side_effect = TimeoutError(KEY)
        push.auto_weekly(due)
        s.now.return_value = due + dt.timedelta(days=1)
        push.auto_weekly(s.now())
        self.conn.request.assert_called_once()
        with s.db() as c:
            status = github_digest.snapshot(c)["weeklyStatus"]
            self.assertEqual(status["state"], "uncertain")
            self.assertNotIn(KEY, str(status))

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_weekly_retries_only_offline_before_sending(self, prefs):
        due = self.github_weekly()
        s.now.return_value = due
        self.conn.connect.side_effect = [TimeoutError(), TimeoutError(), TimeoutError(), None]
        with patch("mobile_push.sleep"):
            push.auto_weekly(due)
        with s.db() as c:
            self.assertEqual(github_digest.snapshot(c)["weeklyStatus"]["state"], "pending")
            self.assertFalse(c.execute("SELECT * FROM github_sent").fetchone())
        s.now.return_value = due + dt.timedelta(minutes=14)
        push.auto_weekly(s.now())
        self.conn.request.assert_not_called()
        s.now.return_value = due + dt.timedelta(minutes=15)
        push.auto_weekly(s.now())
        self.conn.request.assert_called_once()
        with s.db() as c:
            self.assertEqual(github_digest.snapshot(c)["weeklyStatus"]["state"], "accepted")

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_weekly_skips_stale_cache_but_catches_up_this_week(self, prefs):
        due = self.github_weekly()
        s.now.return_value = due
        with s.db() as c:
            c.execute("UPDATE github_cache SET synced=? WHERE source='weekly'",
                      ((due - dt.timedelta(days=1)).isoformat(),))
        push.auto_weekly(due)
        self.conn.request.assert_not_called()
        s.now.return_value = due + dt.timedelta(days=1)
        with s.db() as c:
            c.execute("UPDATE github_cache SET synced=? WHERE source='weekly'", (s.stamp(),))
        push.auto_weekly(s.now())
        self.conn.request.assert_called_once()

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_papers_wechat_and_github_share_complete_notification_title(self, prefs):
        self.github_update()
        self.issue_with_posts()
        with patch.object(push, "_posts_enabled", return_value=True):
            push.auto_daily(self.day)
        title, body = self.form()
        self.assertLessEqual(len(title), 32)
        self.assertIn("GitHub 1 项", title)
        self.assertIn("推文 2 篇", title)
        self.assertIn("SiC transport", body)
        self.assertIn("owner/project", body)
        self.assertEqual(body.count("https://mp.weixin.qq.com/"), 2)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    async def test_slow_github_after_late_wake_can_fill_an_empty_day_without_replay(self, prefs):
        ready = Event()

        def finish_late():
            if ready.wait(5):
                self.github_update()

        late = self.at + dt.timedelta(hours=3)
        with patch.object(s, "now", return_value=late), patch.object(github_digest, "refresh", side_effect=finish_late):
            job = delivery._start_github()
            future, _ = job
            with patch.object(delivery.asyncio, "wait", return_value=(set(), {future})):
                await delivery._wait_github(job)
            delivery.catch_up(late)
            self.https.assert_not_called()
            ready.set()
            await future
            delivery.catch_up(late)
        self.conn.request.assert_called_once()
        self.assertIn("GitHub", self.form()[1])

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    async def test_prior_daily_acceptance_survives_restart_and_github_activation(self, prefs):
        with s.db() as c:
            c.execute("INSERT INTO mobile_push_history(date,daily,state) VALUES(?,1,'accepted')", (self.day,))
        self.github_update()
        s.init()
        await delivery.tick(self.at)
        delivery.catch_up(self.at + dt.timedelta(hours=1))
        self.https.assert_not_called()
        with s.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM github_sent").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT count(*) FROM mobile_push_history").fetchone()[0], 1)
            self.assertEqual(c.execute("SELECT count(*) FROM mobile_outbox").fetchone()[0], 0)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_optional_github_failure_rolls_back_supplement_only(self, prefs):
        self.github_update()
        self.issue(1)

        def fail(c, day, body):
            c.execute("INSERT INTO github_sent VALUES('bad','bad','weekly',?)", (day,))
            raise ValueError("corrupt cache")
        with patch.object(github_digest, "append_mobile", side_effect=fail):
            push.auto_daily(self.day)
        self.assertIn("news1", self.form()[1])
        with s.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM github_sent").fetchone()[0], 0)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_manual_action_never_claims_github_updates(self, prefs):
        self.github_update()
        self.issue(1)
        push.push_today()
        self.assertNotIn("GitHub", self.form()[1])
        with s.db() as c:
            self.assertTrue(github_digest.has_mobile(c, self.day))

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_failed_config_update_preserves_authorized_queue(self, prefs):
        self.issue(1)
        with patch.object(push, "_path", return_value=s.DATA / "fake"), patch.object(
                config_storage, "write", side_effect=ValueError("fail")):
            with self.assertRaisesRegex(ValueError, "fail"):
                push.configure("", False, "digest")
        push.resume_pending(self.at)
        self.conn.request.assert_called_once()

    def test_metadata_only_refresh_preserves_verified_abstract_for_identical_public_source(self):
        with s.db() as c:
            doc = s.put(c, dict(PAPER, excerpt="Public abstract", evidence="论文摘要",
                                abstract_source="OpenAlex"), 0, "openalex")
            s.put(c, dict(PAPER, excerpt="Description", evidence="订阅描述"), 0, "openalex")
            paper = s.visible(c, 1)[doc]
            self.assertEqual((paper["excerpt"], paper["abstract_source"]), ("Public abstract", "OpenAlex"))
            s.put(c, dict(PAPER, title="Corrected title"), 0, "openalex")
            self.assertNotEqual(s.visible(c, 1)[doc]["excerpt"], "Public abstract")

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_disabling_during_connection_recovery_prevents_post(self, prefs):
        self.issue(1)
        self.conn.connect.side_effect = [TimeoutError(KEY), None]

        def disable(delay):
            prefs.return_value = (KEY, False, "links")

        with patch("mobile_push.sleep", side_effect=disable):
            push.auto_daily(self.day)
        self.conn.request.assert_not_called()
        self.assertEqual(push.public_config()["last"]["state"], "rejected")

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_waking_next_day_does_not_post_yesterdays_issue(self, prefs):
        self.issue(1)

        def wake():
            s.now.return_value = self.at + dt.timedelta(days=1)

        self.conn.connect.side_effect = wake
        push.auto_daily(self.day)
        self.conn.connect.assert_called_once()
        self.conn.request.assert_not_called()
        last = push.public_config()["last"]
        self.assertEqual((last["date"], last["state"]), (self.day, "rejected"))

    def test_direct_post_does_not_retry_tls_or_response_failures(self):
        for phase, error, state in (
            (self.conn.connect, ssl.SSLCertVerificationError(KEY), "rejected"),
            (self.conn.getresponse, ConnectionResetError(KEY), "uncertain"),
            (self.response.read, TimeoutError(KEY), "uncertain"),
        ):
            with self.subTest(error=type(error).__name__), patch("mobile_push.sleep") as wait:
                self.https.reset_mock()
                phase.side_effect = error
                self.assertEqual(push._post(KEY, "title", "body"), state)
                self.https.assert_called_once()
                self.assertEqual(self.conn.request.call_count, 0 if phase is self.conn.connect else 1)
                wait.assert_not_called()
                phase.side_effect = None

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_rejection_redirect_malformed_response_and_timeout_hide_key(self, _settings):
        for status, reply, state in (
            (302, b"", "rejected"),
            (503, b"", "uncertain"),
            (200, s.pack(dict(code=40001, message=KEY)).encode(), "rejected"),
            (200, b'{"code":false}', "uncertain"),
            (200, b"invalid", "uncertain"),
        ):
            self.response.status = status
            self.response.read.return_value = reply
            result = push.test()
            self.assertEqual(result["last"]["state"], state)
            self.assertNotIn(KEY, str(result))
        self.conn.request.side_effect = TimeoutError(KEY)
        result = push.test()
        self.assertEqual(result["last"]["state"], "uncertain")
        self.assertNotIn(KEY, str(result))
        self.assertEqual(self.conn.request.call_count, 6)
        self.assertEqual(self.https.call_count, 6)

    @patch("mobile_push._preferences", return_value=(KEY, True, "digest"))
    async def test_late_refresh_keeps_local_digest_when_enrichment_fails(self, _settings):
        with s.db() as c:
            s.put(c, PAPER, 0, "openalex")
        late = self.at + dt.timedelta(minutes=4)
        with (patch("labbrief.store.now", return_value=late),
              patch.object(delivery.editor, "refresh", return_value=True),
              patch.object(delivery.editor, "enrich", side_effect=TimeoutError)):
            await delivery.refresh()
            self.conn.request.assert_called_once()
            delivery.catch_up(late)
        self.conn.request.assert_called_once()
        self.assertIn("仅题录", self.form()[1])

    async def test_legacy_wakeup_retries_only_failed_active_paper_sources_once(self):
        stamp = self.day + "T07:32:00+08:00"
        with s.db() as c:
            c.execute("DELETE FROM switches WHERE code='topic_search'")
            for code in s.SOURCES:
                error = "HTTP 503" if code in ("npj", "prl") else None
                c.execute("INSERT INTO health VALUES(?,?,?,?,?)", (code, stamp, None, 0, error))
            c.execute("UPDATE switches SET enabled=1 WHERE code='npj'")
            c.execute("UPDATE switches SET enabled=0 WHERE code='prl'")
        at = self.at - dt.timedelta(minutes=6)
        with (patch("labbrief.store.now", return_value=at),
              patch.object(delivery.editor, "read_source", side_effect=TimeoutError) as fetch):
            await delivery.resume_demo(at)
            await delivery.resume_demo(at + dt.timedelta(minutes=1))
        fetch.assert_called_once_with("npj")
        self.https.assert_not_called()

    def test_relative_collection_and_retry_slots_include_both_midnight_boundaries(self):
        def at(hour, minute, days=0):
            return self.at.replace(hour=hour, minute=minute) + dt.timedelta(days=days)

        for due, time in ((at(7, 0), "07:00"), (at(12, 54), "12:54"),
                          (at(0, 0), "00:00"), (at(0, 23), "00:23"), (at(23, 59), "23:59")):
            first = due - dt.timedelta(minutes=30)
            retry = due - dt.timedelta(minutes=10)
            late = due + dt.timedelta(hours=1)
            with self.subTest(time=time):
                for current in (first, retry, due):
                    slots = delivery._collection_window(current, time)
                    self.assertEqual(slots, (due, first, retry, first))
                self.assertEqual(delivery._collection_window(late, time)[3], late)
        self.assertIsNone(delivery._collection_window(at(6, 29), "07:00")[3])

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    async def test_early_wake_refreshes_before_issue_and_cannot_send_ahead(self, prefs):
        due = self.at.replace(hour=7)
        wake = due - dt.timedelta(minutes=14)
        with s.db() as c:
            rules = s.rules(c, 1)
            rules.update(time="07:00")
            rules["topics"]["paper"]["any"] = ["SiC"]
            s.save_rules(c, 1, rules)
            c.execute("UPDATE switches SET enabled=0 WHERE code='arxiv'")
        with (patch("labbrief.store.now", return_value=wake),
              patch.object(delivery.editor, "read_source", return_value=[dict(PAPER, date=self.day)]) as fetch,
              patch.object(github_digest, "refresh", side_effect=TimeoutError) as github,
              patch.object(delivery.editor, "enrich")):
            await delivery.resume_demo(wake)
            fetch.assert_called_once()
            github.assert_called_once()
            self.https.assert_not_called()
        with patch("labbrief.store.now", return_value=due):
            await delivery.tick(due)
            self.assertIn("SiC transport", self.form()[1])
            await delivery.tick(due)
            self.conn.request.assert_called_once()

    def test_retry_uses_previous_evenings_failures_once_for_midnight_digest(self):
        due = self.at.replace(hour=0, minute=5)
        attempted = (due - dt.timedelta(minutes=28)).isoformat()
        retry = due - dt.timedelta(minutes=10)
        with s.db() as c:
            rules = s.rules(c, 1)
            rules.update(time="00:05")
            rules["topics"]["paper"]["any"] = ["SiC"]
            s.save_rules(c, 1, rules)
            c.execute("INSERT INTO health VALUES('openalex',?,NULL,0,'HTTP 503')", (attempted,))
        with (patch("labbrief.store.now", return_value=retry),
              patch.object(delivery.editor, "read_source", side_effect=TimeoutError) as fetch):
            delivery.retry_morning_sources(retry - dt.timedelta(minutes=1))
            fetch.assert_not_called()
            delivery.retry_morning_sources(retry)
            delivery.retry_morning_sources(due - dt.timedelta(minutes=2))
            delivery.retry_morning_sources(due)
            fetch.assert_called_once()

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    async def test_scheduled_daily_claim_commits_before_network_and_survives_restart(self, _settings):
        with s.db() as c:
            s.put(c, PAPER, 0, "openalex")
        push.test()
        self.conn.request.reset_mock()
        checked = []

        def timeout(*args):
            with s.db() as c:
                c.execute("PRAGMA busy_timeout=0")
                c.execute("BEGIN IMMEDIATE")
                row = c.execute("SELECT state FROM mobile_push_history WHERE daily=1").fetchone()
                checked.append(row[0])
            raise TimeoutError(KEY)

        self.conn.request.side_effect = timeout
        transport = AsyncMock()
        await delivery.tick(self.at, transport)
        self.assertEqual(checked, ["uncertain"])
        s.init()
        await delivery.tick(self.at, transport)
        delivery.catch_up(self.at + dt.timedelta(hours=2))
        push.auto_daily(self.day)
        with self.assertRaisesRegex(ValueError, "已经尝试"):
            push.push_today()
        self.assertEqual(push.public_config()["last"]["state"], "uncertain")
        self.conn.request.assert_called_once()
        transport.assert_not_called()

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    def test_only_new_today_catchup_can_push(self, _settings):
        with s.db() as c:
            s.put(c, PAPER, 0, "openalex")
        delivery.catch_up(self.at - dt.timedelta(minutes=1))
        self.https.assert_not_called()
        late = self.at + dt.timedelta(hours=1)
        delivery.catch_up(late)
        delivery.catch_up(late)
        self.conn.request.assert_called_once()
        self.assertIn(self.day, self.form()[0])
        with patch("labbrief.store.now", return_value=late + dt.timedelta(days=1)):
            push.auto_daily(self.day)
            with self.assertRaisesRegex(ValueError, "还没有生成"):
                push.push_today()
            with s.db() as c:
                s.put(c, dict(PAPER, title="SiC private", doi="10.1234/private"), 1, "ris")
            delivery.catch_up()
            with self.assertRaisesRegex(ValueError, "公开来源"):
                push.push_today()
        self.conn.request.assert_called_once()
