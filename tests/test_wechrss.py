"""Offline tests for per-user WechRss integration (no real WeChat/WeRead network calls)."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from labbrief import store as s
from labbrief.feeds import wechrss, wxfeeds

SHORT_LINK = "https://mp.weixin.qq.com/s/article_demo_1"
LONG_LINK = "https://mp.weixin.qq.com/s?__biz=MzA3NTA4MzA0NQ==&mid=2650000001&idx=1&sn=abc123&chksm=junk"
BOOK_ID = "MP_WXS_3075083045"


def _make_articles():
    _, fetcher, _ = wechrss._load_upstream()
    base = 1777777700
    return [
        fetcher.Article(
            review_id=f"rev_{i}",
            book_id=BOOK_ID,
            title=f"前沿进展 {i}" if i != 11 else "【广告】机器学习力场培训班",
            summary=f"摘要 {i}",
            url="" if i % 2 == 0 else f"https://mp.weixin.qq.com/s/art_{i}",
            publish_at=base + i,
            original_id="" if i % 2 == 0 else f"art_{i}",
        )
        for i in range(12)
    ]


def _make_creds(vid: str, name: str, token: str = "tok_1", refresh: str = "ref_1"):
    weread_auth, _, _ = wechrss._load_upstream()
    return weread_auth.WeReadCredentials(
        vid=vid,
        accessToken=token,
        refreshToken=refresh,
        deviceId="eink3346912250000000000000000001",
        name=name,
        updatedAt=int(time.time()),
    )


class WechRssTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        for ctx in [
            patch.multiple(s, DATA=self.home, DB=self.home / "team.sqlite3", DEMO=False),
            patch.dict(os.environ, LAB_TEAM_PREVIEW="0"),
        ]:
            ctx.start()
            self.addCleanup(ctx.stop)
        with wechrss._managers_lock:
            wechrss._managers.clear()
        s.init()
        with s.db() as c:
            c.executemany(
                "INSERT INTO users(id,name,admin) VALUES(?,?,?)", [(1, "组长", 1), (2, "学生", 0)]
            )

    def tearDown(self):
        with wechrss._managers_lock:
            for mgr in wechrss._managers.values():
                try:
                    mgr.cancel()
                except Exception:
                    pass
            wechrss._managers.clear()

    def test_normalize_and_private_pending(self):
        for bad in (
            "ftp://mp.weixin.qq.com/s/abc",
            "https://127.0.0.1/s/abc",
            "https://mp.weixin.qq.com.evil/s/abc",
            "https://mp.weixin.qq.com/s/abc/extra",
            "https://mp.weixin.qq.com/s?mid=123",
            SHORT_LINK + "%0A",
            SHORT_LINK + "\nmore",
            "MP_WXS_notdigits",
        ):
            with self.assertRaises(ValueError, msg=bad):
                wechrss.normalize(bad)

        self.assertEqual(wechrss.normalize(SHORT_LINK + "?scene=2#rd"), SHORT_LINK)
        self.assertEqual(
            wechrss.normalize(LONG_LINK),
            "https://mp.weixin.qq.com/s?__biz=MzA3NTA4MzA0NQ%3D%3D&mid=2650000001&idx=1&sn=abc123",
        )
        self.assertEqual(wechrss.normalize(BOOK_ID), BOOK_ID)

        # Without login, link is saved only for the requesting user
        res = wechrss.subscribe(1, SHORT_LINK + "?scene=1", "paper")
        self.assertTrue(res["pending"])
        res2 = wechrss.subscribe(1, SHORT_LINK, "ai")
        self.assertTrue(res2["pending"])
        with s.db() as c:
            self.assertEqual(wxfeeds.pending(c, 1), [dict(link=SHORT_LINK, topic="ai")])
            self.assertEqual(wxfeeds.pending(c, 2), [])

    def test_per_user_qr_login_and_isolation(self):
        weread_auth, _, _ = wechrss._load_upstream()

        def fake_auth_factory(vid, name):
            client = MagicMock()
            client.request_qr.return_value = weread_auth.QRRequest(
                uuid=f"uuid-{vid}",
                confirm_url=f"https://open.weixin.qq.com/connect/confirm?uuid=uuid-{vid}",
                qr_data_uri="data:image/png;base64,AAAA",
            )
            client.poll_qr_once.return_value = weread_auth.PollResult(
                status="confirmed", errcode=405, wx_code=f"code-{vid}"
            )
            client.exchange_qr.return_value = _make_creds(vid, name)
            client.initialize_feature.return_value = weread_auth.SessionInitResult()
            return client

        with patch("labbrief.feeds.wechrss._auth_client", return_value=fake_auth_factory("10001", "用户甲")):
            wechrss.start_login(1)
            for _ in range(40):
                st = wechrss.status(1)
                if st["loggedIn"]:
                    break
                time.sleep(0.05)

        st1 = wechrss.status(1)
        st2 = wechrss.status(2)
        self.assertTrue(st1["loggedIn"])
        self.assertEqual(st1["account"], "用户甲")
        self.assertFalse(st2["loggedIn"])
        # Never leak raw tokens
        serialized = str(st1)
        self.assertNotIn("tok_1", serialized)
        self.assertNotIn("ref_1", serialized)
        self.assertNotIn("eink334691225", serialized)

        # User 2 logs in independently
        with patch("labbrief.feeds.wechrss._auth_client", return_value=fake_auth_factory("20002", "用户乙")):
            wechrss.start_login(2)
            for _ in range(40):
                if wechrss.status(2)["loggedIn"]:
                    break
                time.sleep(0.05)

        self.assertTrue(wechrss.status(2)["loggedIn"])
        self.assertEqual(wechrss.status(2)["account"], "用户乙")

        # User 1 logging out does not affect User 2
        wechrss.logout(1)
        self.assertFalse(wechrss.status(1)["loggedIn"])
        self.assertTrue(wechrss.status(2)["loggedIn"])

    def test_per_user_fetch_ads_and_auto_refresh(self):
        _, fetcher, identity_mod = wechrss._load_upstream()
        wechrss.save_credentials(1, _make_creds("10001", "用户甲", token="tok_u1"))
        wechrss.save_credentials(2, _make_creds("20002", "用户乙", token="tok_u2"))

        articles = _make_articles()
        seen_tokens = []

        class FakeClient:
            def __init__(self, access_token, vid, **kwargs):
                self.token = access_token
                self.vid = str(vid)

            def get_info(self, book_id):
                seen_tokens.append(("info", self.token))
                return {"title": "AI4Mat前沿", "bookId": book_id}

            def get_articles(self, book_id, count=10, synckey=0):
                seen_tokens.append(("articles", self.token))
                if self.token == "tok_expired":
                    raise fetcher.AuthExpiredError("expired")
                return list(articles)

            def resolve_article_url(self, review_id):
                return f"https://mp.weixin.qq.com/s/{review_id}"

        fake_ident = identity_mod.ArticleIdentity(
            article_url=SHORT_LINK,
            resolved_url=SHORT_LINK,
            biz="MzA3NTA4MzA0NQ==",
            bid="3075083045",
            book_id=BOOK_ID,
            title="示例文章",
            account_name="AI4Mat前沿",
            method="html-biz",
        )

        # Real resolve_article_identity on a long URL with __biz (zero network)
        with patch.object(fetcher, "WeReadMobileClient", FakeClient):
            book_id, name = wechrss.identify(1, wechrss.normalize(LONG_LINK))
            self.assertEqual(book_id, BOOK_ID)
            self.assertEqual(name, "AI4Mat前沿")

        with (
            patch.object(identity_mod, "resolve_article_identity", return_value=fake_ident),
            patch.object(fetcher, "WeReadMobileClient", FakeClient),
        ):
            r1 = wechrss.subscribe(1, SHORT_LINK, "ai")
            self.assertEqual(r1["count"], 10)
            self.assertEqual(r1["name"], "AI4Mat前沿")

            with s.db() as c:
                docs1 = list(s.visible(c, 1).values())
                self.assertEqual(len(docs1), 10)
                self.assertEqual(sum(bool(x["blocked"]) for x in docs1), 1)
                self.assertEqual(len(s.visible(c, 2)), 0)

            r2 = wechrss.subscribe(2, SHORT_LINK, "paper")
            self.assertEqual(r2["feed"], r1["feed"])
            self.assertEqual(r2["count"], 10)
            self.assertIn(("articles", "tok_u1"), seen_tokens)
            self.assertIn(("articles", "tok_u2"), seen_tokens)

            # Expire cache and log out user 1; user 2 still refreshes cleanly with own creds
            with s.db() as c:
                c.execute("UPDATE wechrss_cache SET checked=0")
            wechrss.logout(1)
            wxfeeds.refresh_all()
            with s.db() as c:
                sub1 = wxfeeds.subscriptions(c, 1)[0]
                sub2 = wxfeeds.subscriptions(c, 2)[0]
                self.assertIn("扫码登录", sub1["error"])
                self.assertIsNone(sub2["error"])

            # Auto-refresh when token expires for user 2
            wechrss.save_credentials(2, _make_creds("20002", "用户乙", token="tok_expired"))
            with s.db() as c:
                c.execute("UPDATE wechrss_cache SET checked=0")
            fake_auth = MagicMock()
            fake_auth.refresh.return_value = _make_creds("20002", "用户乙", token="tok_renewed")
            with patch("labbrief.feeds.wechrss._auth_client", return_value=fake_auth):
                res_sync = wxfeeds.sync(r2["feed"], 2)
            self.assertIsNone(res_sync["error"])
            self.assertEqual(res_sync["count"], 10)
            self.assertEqual(wechrss.load_credentials(2).accessToken, "tok_renewed")

    def test_http_endpoints_and_member_removal(self):
        from fastapi.testclient import TestClient

        import server

        with s.db() as c:
            tok_admin = s.temp_token(c, 1, "session", 3600)
            tok_member = s.temp_token(c, 2, "session", 3600)

        c_admin = TestClient(
            server.app,
            base_url="http://127.0.0.1",
            headers={"X-Lab": "1"},
            cookies={server.COOKIE: tok_admin},
        )
        c_member = TestClient(
            server.app,
            base_url="http://127.0.0.1",
            headers={"X-Lab": "1"},
            cookies={server.COOKIE: tok_member},
        )

        # Old admin WeWe endpoints are gone
        self.assertEqual(c_admin.get("/api/admin/wewe").status_code, 404)
        self.assertEqual(c_admin.post("/api/admin/wewe/start", json={}).status_code, 404)

        # Non-admin member manages their own WechRss login & logout
        wechrss.save_credentials(2, _make_creds("20002", "学生账号"))
        r_m = c_member.get("/api/wechrss/status")
        self.assertEqual(r_m.status_code, 200)
        self.assertTrue(r_m.json()["loggedIn"])
        self.assertEqual(r_m.json()["account"], "学生账号")

        # Admin does NOT see member's WeRead login
        r_a = c_admin.get("/api/wechrss/status")
        self.assertEqual(r_a.status_code, 200)
        self.assertFalse(r_a.json()["loggedIn"])

        # Removing member clears their WechRss credentials
        self.assertEqual(c_admin.post("/api/admin/remove/2", json={}).status_code, 200)
        self.assertIsNone(wechrss.load_credentials(2))


if __name__ == "__main__":
    unittest.main()
