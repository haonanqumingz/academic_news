"""Offline checks for personal, out-of-catalog WeChat RSS subscriptions."""

import json
import socket
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

from labbrief import store as s
from labbrief.feeds import public_wechat as public, wechat_articles, wx_directory, wxfeeds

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
        with s.db() as c:
            prefs = s.rules(c, 1)
            prefs["topics"]["paper"]["any"] = ["声子传输"]
            s.save_rules(c, 1, prefs)

    def test_bestblogs_only_accepts_public_catalog_feeds(self):
        page, prefix = wx_directory.LISTS[wx_directory.BEST]
        good = "a" * 40 + ".xml"
        other = "b" * 40 + ".xml"
        invalid = [
            prefix.replace("https:", "http:") + other,
            prefix.replace(".dev/", ".dev.example.org/") + other,
            wx_directory.LISTS[wx_directory.XLAB][1] + other,
            prefix + "../" + other, prefix + other + "?key=example", prefix + other + "#fragment",
            prefix + "arbitrary.xml", prefix + other + "/more",
        ]
        rows = "".join(f'<outline text="其他" xmlUrl="{url}"/>' for url in invalid)
        body = f"""<opml version="2.0"><body><outline text="分类">
            <outline type="rss" text="城市生态" xmlUrl="{prefix}{good}"/>
            <outline type="rss" text="不应覆盖" xmlUrl="{prefix}{good}"/>
            <outline type="link" text="普通链接" xmlUrl="{prefix}{other}"/>
            <outline text="{'超' * 101}" xmlUrl="{prefix}{other}"/>
            <outline text="&lt;script&gt;" xmlUrl="{prefix}{other}"/>
            <outline text="   " xmlUrl="{prefix}{other}"/>
            {rows}
        </outline></body></opml>""".encode()
        with patch.object(wx_directory.sources, "fetch", return_value=body) as fetch:
            self.assertEqual(wx_directory.read_list(wx_directory.BEST), {good: "城市生态"})
            fetch.assert_called_once_with(page, timeout=(5, 12), allow_redirects=False)
        for data in (b"bad", b"<opml/>", b"<!DOCTYPE opml>" + body,
                     b'<!DOCTYPE opml [<!ENTITY test SYSTEM "file:///unused">]>' + body):
            with patch.object(wx_directory.sources, "fetch", return_value=data), self.assertRaises(ValueError):
                wx_directory.read_list(wx_directory.BEST)
        with patch.object(s, "PERSONAL", False), patch.object(wx_directory.sources, "fetch") as fetch:
            for action in (wx_directory.refresh, wx_directory.directory):
                with self.assertRaises(ValueError):
                    action()
            with self.assertRaises(ValueError):
                wx_directory.read_list(wx_directory.BEST)
            fetch.assert_not_called()

    def test_bestblogs_extends_older_cache_offline_and_preserves_subscription_checks(self):
        xlab, pei, best = wx_directory.XLAB, wx_directory.PEI, wx_directory.BEST
        page, prefix = wx_directory.LISTS[best]
        cache = s.DATA / "wx-extended.json"
        legacy = {xlab: {"old.xml": "原始目录"}, pei: {"old2.xml": "公开旧刊"}}
        cache.write_text(json.dumps(legacy), "utf-8")
        self.assertEqual(wx_directory._cache(), {**legacy, best: {}})
        good = "a" * 40 + ".xml"
        entries = {good: "城市生态研究", "b" * 40 + ".xml": "原始 目录",
                   "c" * 40 + ".xml": "城市生态研究", "d" * 40 + ".xml": "科技期刊"}

        def page_content(url, **kwargs):
            if url != page:
                raise OSError("offline")
            rows = "".join(f'<outline text="{name}" xmlUrl="{prefix}{file}"/>' for file, name in entries.items())
            return f"<opml><body>{rows}</body></opml>".encode()

        with patch.object(wxfeeds, "catalog", side_effect=lambda **kw: {"local": "科技期刊"}), \
                patch.object(public, "_download") as download:
            with patch.object(wx_directory.sources, "fetch", side_effect=page_content):
                self.assertEqual(set(wx_directory.refresh()), {xlab, pei})
            with patch.object(wx_directory.sources, "fetch", side_effect=OSError("offline")):
                self.assertIn(best, wx_directory.refresh())
            data = json.loads(cache.read_text("utf-8"))
            self.assertEqual(data, {**legacy, best: entries})
            data[best].update({"../invalid.xml": "异常地址", "e" * 40 + ".xml": ["异常名称"]})
            cache.write_text(json.dumps(data), "utf-8")
            names, providers, urls = wx_directory.directory()
            feed, = [key for key in providers if providers[key] == best]
            self.assertEqual((names[feed], urls[feed]), ("城市生态研究", prefix + good))
            self.assertIn("公开旧刊", names.values())
            self.assertEqual(names["local"], "科技期刊")
            download.assert_not_called()
            download.return_value = rss(SHORT, name="不匹配")
            with self.assertRaisesRegex(ValueError, "名称与目录不一致"):
                wxfeeds.change(1, feed, "follow", "paper")
            with s.db() as c:
                self.assertFalse(wxfeeds.subscriptions(c, 1))
            download.return_value = rss(SHORT, name="城市生态研究")
            self.assertEqual(wxfeeds.change(1, feed, "follow", "paper")["count"], 1)
            download.assert_called_with(prefix + good)

    def test_dated_chip_feeds_only_replace_verified_directory_duplicates(self):
        xlab, pei, best = wx_directory.XLAB, wx_directory.PEI, wx_directory.BEST
        names = ["半导体行业观察", "半导体芯闻", "半导体产业纵横", "城市生态"]
        old = {f"old-{i}.xml": name for i, name in enumerate(names)}
        new = {str(i) * 40 + ".xml": name for i, name in enumerate(names)}
        listings = {xlab: {}, pei: old, best: new}

        def choices():
            accounts, providers, urls = wx_directory.directory()
            self.assertEqual(len(urls), len(names))
            return {accounts[k]: providers[k] for k in urls}

        with patch.object(wxfeeds, "catalog", side_effect=dict), \
                patch.object(wx_directory, "_cache", return_value=listings), \
                patch.object(public, "_download") as get:
            self.assertEqual(choices(), dict(zip(names, [best, best, pei, pei])))
            listings[best] = {"../invalid.xml": names[0]}
            self.assertEqual(choices(), dict.fromkeys(names, pei))
            del listings[best]
            self.assertEqual(choices(), dict.fromkeys(names, pei))
            get.assert_not_called()

    def test_dated_directory_match_preserves_existing_subscription_and_sync_url(self):
        pei, best = wx_directory.PEI, wx_directory.BEST
        name = "半导体行业观察"
        old = wx_directory.LISTS[pei][1] + "old.xml"
        new = "a" * 40 + ".xml"
        listings = {provider: {} for provider in wx_directory.LISTS}
        listings[pei] = {"old.xml": name}
        with patch.object(wxfeeds, "catalog", side_effect=dict), \
                patch.object(wx_directory, "_cache", return_value=listings), \
                patch.object(public, "_download", return_value=rss(SHORT, name=name)) as get:
            saved = public.subscribe(old)["feed"]
            listings[best] = {new: name}
            _, providers, urls = wx_directory.directory()
            current, = urls
            self.assertNotEqual(current, saved)
            self.assertEqual((providers[current], urls[current]), (best, wx_directory.LISTS[best][1] + new))
            with self.assertRaisesRegex(ValueError, "已订阅"):
                wxfeeds.change(1, current, "follow", "paper")
            get.reset_mock()
            wxfeeds.refresh_all()
            get.assert_called_once_with(old)
            with s.db() as c:
                rows = c.execute("SELECT feed,url FROM personal_wx_rss JOIN wx_subs USING(feed) WHERE active")
                self.assertEqual(list(map(tuple, rows)), [(saved, old)])

    def test_former_builtin_is_discoverable_and_opt_in_after_catalog_refresh(self):
        feed = "gh_41c13c76eca8.xml"
        link = article(wxfeeds.account_ids()[feed]).replace("&amp;", "&")
        with s.db() as c:
            self.assertFalse(any(s.enabled(c, code) for code in wxfeeds.BUILTIN))
        with patch.object(wxfeeds.sources, "wechat_data", return_value=b'[{"Id":"gh_123456789abc.xml","Title":"New"}]'):
            self.assertEqual(wxfeeds.catalog(update=True)[feed], "材料人")
        self.assertEqual(wx_directory.directory()[0][feed], "材料人")
        self.assertEqual(wechat_articles.resolve(link)["feed"], feed)
        with s.db() as c:
            self.assertFalse(wxfeeds.builtins(s.modules(c)))
            self.assertFalse(wxfeeds.subscriptions(c, 1))
        rows = [dict(type="clue", title="声子传输", url=link, date=s.now().date().isoformat())]
        with patch.object(wxfeeds, "fetch_feed", return_value=rows) as fetch:
            wxfeeds.refresh_all()
            fetch.assert_not_called()
            self.assertEqual(wxfeeds.change(1, feed, "follow", "paper")["matched"], 1)
            with s.db() as c:
                item, = s.visible(c, 1).values()
                self.assertTrue(item["private"] and item["followed"])
                self.assertEqual(item["wxFeed"], feed)
                self.assertFalse(s.enabled(c, "wxmat"))
            wxfeeds.change(1, feed, "remove", "paper")
            wxfeeds.refresh_all()
            fetch.assert_called_once_with(feed, 1)
        with s.db() as c:
            self.assertFalse(wxfeeds.subscriptions(c, 1))
            self.assertFalse(s.visible(c, 1))

    def test_former_builtin_rss_respects_profile_and_cannot_duplicate(self):
        feed = "gh_41c13c76eca8.xml"
        with s.db() as c:
            c.execute("DELETE FROM switches WHERE code='topic_search'")
            self.assertIn(feed, wxfeeds.builtins(s.modules(c)))
        with patch.object(public, "_download", return_value=rss(SHORT, name="材料人")):
            with self.assertRaisesRegex(ValueError, "已内置"):
                wxfeeds.change(1, feed, "follow", "paper")
            with self.assertRaisesRegex(ValueError, "已内置"):
                public.subscribe(URL)
            with s.db() as c:
                c.execute("INSERT INTO switches VALUES('topic_search',1)")
            self.assertEqual(public.subscribe(URL)["name"], "材料人")
            with patch.object(wxfeeds, "fetch_feed") as fetch, self.assertRaisesRegex(ValueError, "已订阅"):
                wxfeeds.change(1, feed, "follow", "paper")
            fetch.assert_not_called()

    def test_unknown_long_link_uses_only_public_fields_to_suggest_a_directory_entry(self):
        url = article("YWJjZGVm").replace("&amp;", "&")
        feed = "rss-" + "a" * 32
        directory = ({feed: "城市研究"}, {}, {feed: URL})
        html = ('<script>var biz="YWJjZGVm"</script><span id="js_name">城市研究</span>'
                '<meta property="og:title" content="公共交通的作用">')
        response = MagicMock(status_code=200)
        response.iter_content.return_value = [html.encode()]
        with patch.object(wx_directory, "directory", return_value=directory), \
                patch.object(wechat_articles.requests, "get", return_value=response) as get:
            result = wechat_articles.resolve(url + "&scene=12&pass_ticket=private&key=private#wechat_redirect")
            get.assert_called_once_with(url, allow_redirects=False, timeout=(3, 5), stream=True)
            response.close.assert_called_once()
        self.assertEqual((result["url"], result["name"], result["feed"], result["title"]),
                         (url, "城市研究", feed, "公共交通的作用"))
        with s.db() as c:
            self.assertFalse(wxfeeds.subscriptions(c, 1))
            self.assertFalse(s.visible(c, 1))

    def test_long_link_identity_mismatch_failure_and_bookmark(self):
        url = article("YWJjZGVm").replace("&amp;", "&")
        response = MagicMock(status_code=200)
        response.iter_content.return_value = [
            b'<script>var biz="ZGlmZmVyZW50"</script><span id="js_name">Wrong account</span>'
            b'<meta property="og:title" content="Wrong post">'
        ]
        with patch.object(wechat_articles.requests, "get", return_value=response) as get:
            result = wechat_articles.resolve(url)
            self.assertFalse(result["feed"] or result["name"] or result["title"])
            response.status_code = 302
            response.headers = {"Location": "https://example.org/check"}
            self.assertFalse(wechat_articles.resolve(url)["feed"])
            get.side_effect = OSError("private")
            self.assertFalse(wechat_articles.resolve(url)["title"])
            self.assertEqual(get.call_count, 3)
            saved = wechat_articles.bookmark(url, "本地标题")
            result = wechat_articles.resolve(url)
            self.assertEqual((result["doc"], result["title"]), (saved["id"], "本地标题"))
            self.assertEqual(get.call_count, 3)

    def test_known_rss_account_matches_locally_even_without_any_long_article_in_library(self):
        url = article("YWJjZGVm").replace("&amp;", "&")
        with patch.object(public, "_download", return_value=rss(SHORT)):
            feed = public.subscribe(URL)["feed"]
        with s.db() as c:
            c.execute("UPDATE personal_wx_rss SET biz=? WHERE feed=?", ("YWJjZGVm", feed))
        with patch.object(wechat_articles.requests, "get") as get:
            self.assertEqual(wechat_articles.resolve(url)["feed"], feed)
            self.assertFalse(wechat_articles.resolve(article("sk-notarealkey"))["feed"])
            for bad in (url + "&__biz=another", url.replace(".com/", ".com.evil.test/"), url[:-1]):
                with self.assertRaises(ValueError):
                    wechat_articles.resolve(bad)
            get.assert_not_called()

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
