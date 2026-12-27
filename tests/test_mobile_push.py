"""Offline personal mobile delivery tests. Only synthetic keys and fake HTTP replies."""

import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs

import mobile_push as push
from labbrief import config_storage, editions, store as s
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
                ), 0, "npj")
                ids.append(doc)
            items = s.visible(c, 1)
            entries = [dict(items[i], summary="Private review", reason="Private project", journal="Hidden",
                            headline="Hidden summary", actions=["Private action"]) for i in ids]
            editions.record(c, 1, "daily", self.at, entries, "web")
        return ids

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_old_profiles_keep_link_scope_and_format_changes_are_protected(self):
        path = config_storage.user_path("mobile_push", 1)
        config_storage.write(path, {"enabled": True, "sendkey": KEY})
        self.assertEqual(push.public_config()["format"], "links")
        with patch("labbrief.notifications.mobile_review.review") as review:
            self.issue()
            push.push_today()
            self.assertNotIn("Public Author", self.form()[1])
            self.assertNotIn("12%", self.form()[1])
            review.assert_not_called()
        for mode in ("digest", "review", "links"):
            saved = push.configure("", True, mode)
            self.assertEqual(saved["format"], mode)
            self.assertNotIn(KEY, str(saved))
            self.assertNotIn(KEY.encode(), path.read_bytes())
            self.assertEqual(push.public_config()["format"], mode)
        with self.assertRaises(ValueError):
            push.configure("", True, "unknown")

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
                s.put(c, dict(PAPER, title=f"{i} " + "研" * 695, doi=f"10.1234/test{i}"), 0, "npj")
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
            s.put(c, PAPER, 0, "npj")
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
        self.assertEqual(saved, {"configured": True, "enabled": True, "last": None, "format": "links"})
        path = config_storage.user_path("mobile_push", 1)
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertNotIn(KEY.encode(), path.read_bytes())
        self.assertFalse(push.configure("", False)["enabled"])
        with s.db() as c:
            s.put(c, PAPER, 0, "npj")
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
            s.put(c, dict(PAPER, url="http://localhost/?private=1"), 0, "npj")
            preprint = dict(type="paper", title="Phonons", url="https://arxiv.org/abs/2601.12345")
            s.put(c, preprint, 0, "arxiv")
            s.put(c, dict(type="paper", title="Private search", doi="10.1234/hidden"), 1, "websearch")
            s.put(c, dict(type="paper", title="Internal", url="https://127.0.0.1/read"), 0, "openalex")
            s.put(c, dict(preprint, title="Hidden query", url=preprint["url"] + "?x=1"), 0, "arxiv")
            s.put(c, dict(type="paper", title="Shared", doi="10.1234/manual"), 0, "manual:1")
            s.put(c, dict(type="paper", title="Link http://localhost", doi="10.1234/bad"), 0, "npj")
            s.put(c, dict(type="paper", title="Secret", doi=f"10.1234/{KEY}"), 0, "npj")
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
            doc = s.put(c, PAPER, 0, "npj")
            other = s.put(c, dict(type="paper", title="Phonons", doi="10.1234/phonons"), 0, "npj")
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
                s.put(c, dict(PAPER, title=f"{i} " + "研" * 690, doi=f"10.1234/paper{i}"), 0, "npj")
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
    def test_rejection_redirect_malformed_response_and_timeout_hide_key(self, _settings):
        for status, reply, state in (
            (302, b"", "rejected"),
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
        self.assertEqual(self.conn.request.call_count, 5)
        self.assertEqual(self.https.call_count, 5)

    @patch("mobile_push._preferences", return_value=(KEY, True, "links"))
    async def test_scheduled_daily_claim_commits_before_network_and_survives_restart(self, _settings):
        with s.db() as c:
            s.put(c, PAPER, 0, "npj")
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
            s.put(c, PAPER, 0, "npj")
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
