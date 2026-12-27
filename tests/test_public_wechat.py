"""Offline checks for personal, out-of-catalog WeChat RSS subscriptions."""

import socket
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

from labbrief import store as s
from labbrief.feeds import public_wechat as public, wxfeeds

URL = "https://feeds.example.org/thermal.xml"
SHORT = "https://mp.weixin.qq.com/s/" + "z" * 22


def article(biz):
    return f"https://mp.weixin.qq.com/s?__biz={biz}&amp;mid=17&amp;idx=1&amp;sn={'f' * 32}"


def rss(*urls, name="传热研究"):
    posts = "".join(f"<item><title>声子传输</title><link>{u}</link></item>" for u in urls)
    return f"<rss><channel><title>微信公众号-{name}</title>{posts}</channel></rss>".encode()


class PublicWeChat(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.multiple(s, DATA=home, DB=home / "test.db", PERSONAL=True, DEMO=False))
        stack.enter_context(patch("labbrief.llm.load_config", return_value=None))
        self.dns = stack.enter_context(patch("socket.getaddrinfo"))
        self.dns.side_effect = AssertionError("offline")
        self.socket = stack.enter_context(patch("socket.socket"))
        self.socket.return_value.__enter__.side_effect = AssertionError("offline")
        s.init()

    def test_one_download_private_posts_and_resubscribe(self):
        body = rss(SHORT + "?scene=5", SHORT, "https://example.org/not-wechat")
        with patch.object(public, "_download", return_value=body) as read:
            result = public.subscribe("https://FEEDS.example.org:443/thermal.xml")
            feed = result["feed"]
            self.assertEqual(result, dict(feed="rss-" + s.sha(URL)[:32], name="传热研究",
                                          count=1, matched=1, error=None))
            with self.assertRaisesRegex(ValueError, "已订阅"):
                public.subscribe(URL)
            read.assert_called_once_with(URL)
            with s.db() as c:
                item, = s.visible(c, 1).values()
                self.assertTrue(item["wx"] and item["private"] and item["followed"])
                self.assertEqual((item["url"], item["date"], item["published"]), (SHORT, "", ""))
            wxfeeds.change(1, feed, "remove", "paper")
            with self.assertRaisesRegex(ValueError, "未订阅"):
                public.fetch(feed)
            self.assertEqual(public.subscribe(URL)["feed"], feed)
            self.assertEqual(wxfeeds.sync(feed, 1)["count"], 1)
            with s.db() as c:
                self.assertEqual(len(s.visible(c, 1)), 1)

    def test_atom_and_account_change_on_refresh(self):
        atom = f"""<feed xmlns="http://www.w3.org/2005/Atom"><title>传热研究</title>
            <entry><title>声子传输</title><link href="{article('YWJjZGVm')}"/>
            <updated>2026-11-01T12:00:00+08:00</updated></entry></feed>""".encode()
        with patch.object(public, "_download", return_value=atom):
            feed = public.subscribe(URL)["feed"]
            self.assertEqual(public.fetch(feed)[0]["date"], "2026-11-01")
        with patch.object(public, "_download", return_value=rss(article("YWJjZGVm"), name="别名")):
            with self.assertRaisesRegex(ValueError, "已订阅"):
                public.subscribe(URL + "2")
        with patch.object(public, "_download", return_value=rss(article("ZGlmZmVyZW50"))):
            self.assertTrue(wxfeeds.sync(feed, 1)["error"])
            with s.db() as c:
                self.assertEqual([i["date"] for i in s.visible(c, 1).values()], ["2026-11-01"])

    def test_expected_channel_and_network_checks_on_refresh(self):
        with patch.object(public, "_download", return_value=rss(SHORT, name="Datawhale")):
            with self.assertRaisesRegex(ValueError, "名称与目录不一致"):
                public.subscribe(URL, expected="另一个公众号")
            feed = public.subscribe(URL, expected="DATA whale")["feed"]
        self.dns.side_effect = None
        self.dns.return_value = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 443, 0, 0))]
        with self.assertRaisesRegex(ValueError, "公网"):
            public.fetch(feed)
        self.socket.assert_not_called()
        self.dns.side_effect = OSError("private error text")
        with self.assertRaisesRegex(ValueError, "安全读取") as failure:
            public.fetch(feed)
        self.assertNotIn("private", str(failure.exception))

    def test_invalid_or_known_feed_and_failed_save_leave_nothing(self):
        known = next(iter(wxfeeds.account_ids().values()))
        for body in (b"bad", b"<!DOCTYPE rss><rss/>", rss("https://example.org/"),
                     rss(article("YWJjZGVm"), article("ZGlmZmVyZW50")), rss(article(known))):
            with self.subTest(body=body), patch.object(public, "_download", return_value=body):
                with self.assertRaises(ValueError):
                    public.subscribe(URL)
        with patch.object(public, "_download", return_value=rss(SHORT)):
            with patch.object(wxfeeds, "save_rows", side_effect=ValueError("rollback")):
                with self.assertRaisesRegex(ValueError, "rollback"):
                    public.subscribe(URL)
        with s.db() as c:
            self.assertFalse(wxfeeds.subscriptions(c, 1))
            self.assertIsNone(c.execute("SELECT feed FROM personal_wx_rss").fetchone())
            self.assertFalse(s.visible(c, 1))

    def test_bad_addresses_and_non_personal_mode(self):
        for url in ("http://feeds.example.org/", "https://x:y@feeds.example.org/",
                    "https://127.0.0.1/", "https://[::1]/", "https://feeds.example.org:8080/",
                    URL + "?token=secret", URL + "#secret", URL + "/token/secret"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                public.subscribe(url)
        with patch.object(s, "PERSONAL", False), self.assertRaises(ValueError):
            public.subscribe(URL)
        self.dns.assert_not_called()

    def test_dns_is_pinned_tls_checked_and_redirects_refused(self):
        self.dns.side_effect = None
        public_ip = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))
        self.dns.return_value = [public_ip, (*public_ip[:4], ("10.1.1.1", 443))]
        with self.assertRaisesRegex(ValueError, "公网"):
            public.subscribe(URL)
        self.socket.assert_not_called()
        self.dns.reset_mock()
        self.dns.return_value = [public_ip]
        self.socket.return_value.__enter__.side_effect = None
        sock = self.socket.return_value.__enter__.return_value
        response = MagicMock(status=301)
        with patch("ssl.create_default_context") as tls, patch("http.client.HTTPSConnection") as conn:
            conn.return_value.getresponse.return_value.__enter__.return_value = response
            with self.assertRaisesRegex(ValueError, "最终"):
                public.subscribe(URL)
            self.dns.assert_called_once_with("feeds.example.org", 443, type=socket.SOCK_STREAM)
            sock.connect.assert_called_once_with(public_ip[-1])
            tls.return_value.wrap_socket.assert_called_once_with(
                sock, server_hostname="feeds.example.org"
            )
            response.status = 200
            response.read1.side_effect = [b"X" * 10, b""]
            with patch.object(public, "_LIMIT", 9), self.assertRaisesRegex(ValueError, "超过"):
                public.subscribe(URL)
