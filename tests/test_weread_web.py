"""Browser boundary tests: synthetic responses only. Never open a live browser or account."""
import datetime as dt
import threading
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from labbrief import store as s
from labbrief.feeds import weread as client, weread_web as web
from labbrief.recommendations import semantic

BOOK = "MP_WXS_1234567890"
NAME = "城市与生态"
LINK = "https://mp.weixin.qq.com/s?__biz=MTIzNDU2Nzg5MA%3D%3D&mid=1234&idx=1&sn=" + "f" * 32


def entry(age=0, name=NAME, book=BOOK):
    stamp = int((s.now() - dt.timedelta(days=age)).timestamp())
    return dict(review=dict(reviewId=BOOK + "_WR" + str(age) + "q" * 72,
                            belongBookId=book, bookId="", userVid="private",
                            mpInfo=dict(mp_name=name, title="城市热岛与植被", time=stamp,
                                        content="private note", originalId="opaque")))


class ReaderTests(unittest.TestCase):
    def test_shelf_only_accepts_public_channel_cards_from_tencent(self):
        url = web.ORIGIN + "/web/mp/cover?bookId=" + BOOK
        data = dict(name=NAME, title="personal", profile="private")
        self.assertEqual(web._channel(url, data), (BOOK, NAME))
        for other in (url.replace("qq.com", "qq.com.invalid"), url.replace("https", "http"),
                      url.replace(BOOK, "1234"), url + "&bookId=" + BOOK):
            self.assertIsNone(web._channel(other, data))
        with self.assertRaises(web.Expired):
            web._channel(url, {"errCode": -2012})

    def test_recent_titles_only_canonical_links_and_incremental_cache(self):
        data = dict(reviews=[dict(subReviews=[entry(), entry(), entry(9), entry(1, "其他"),
                                             entry(2, book="MP_WXS_999")])])
        lookup = Mock(return_value=LINK + "&from=share")
        rows, links = web.parse_articles(data, BOOK, NAME, {}, lookup)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], LINK)
        self.assertEqual(rows[0]["excerpt"], "")
        self.assertNotIn("private", str(rows))
        self.assertNotIn("WR0", str(links))
        self.assertEqual(web.parse_articles(data, BOOK, NAME, links, lookup), (rows, links))
        lookup.assert_called_once()
        for url in (LINK.replace("MTIz", "MTIy"), "https://example.com/hi", LINK.split("&sn")[0]):
            with self.assertRaises(web.Unavailable):
                web.parse_articles(data, BOOK, NAME, {}, lambda _: url)

    def test_session_has_only_first_party_data(self):
        ctx = Mock()
        ctx.cookies.return_value = [{"domain": ".weread.qq.com"}, {"domain": ".qq.com"},
                                    {"domain": "weread.qq.com.invalid"}]
        self.assertEqual(web.session(ctx), [{"domain": ".weread.qq.com"}])
        ctx.cookies.return_value = []
        with self.assertRaises(web.Expired):
            web.session(ctx)

    def test_cancelled_sign_in_cannot_restore_credentials(self):
        event = threading.Event()
        with patch.object(client, "_pending", event), patch.object(client, "_notice", ""), \
                patch.object(client, "_available", return_value=False), \
                patch.object(web, "window", return_value=nullcontext(Mock())), \
                patch.object(web, "sign_in", side_effect=lambda *_: client.cancel()), \
                patch.object(client.config_storage, "write") as write:
            client._connect(event)
            write.assert_not_called()

    def test_expiry_stops_automatic_retries_and_network_errors_do_not_erase_login(self):
        with patch.object(client, "_available", return_value=True), patch.object(client, "_path"), \
                patch.object(client, "_load", return_value={"cookies": ["private"]}) as stored, \
                patch.object(web, "window", return_value=nullcontext(Mock())) as window, \
                patch.object(web, "shelf", side_effect=OSError("private")) as shelf, \
                patch.object(client.config_storage, "write") as write:
            with self.assertRaises(web.Unavailable) as err:
                client.accounts()
            self.assertNotIn("private", str(err.exception))
            write.assert_not_called()
            shelf.side_effect = web.Expired()
            with self.assertRaises(web.Expired):
                client.accounts()
            self.assertEqual(write.call_args.args[1], {"expired": True})
            stored.return_value = {"expired": True}
            self.assertEqual(client.status()["state"], "expired")
            with self.assertRaises(web.Expired):
                client.accounts()
            self.assertEqual(window.call_count, 2)

    def test_channel_masthead_alone_does_not_qualify(self):
        post = dict(source=NAME, title="城市 & 生态研究进展：手机摄影", wx=True, type="clue")
        self.assertFalse(semantic.subscription_scores(post, ["生态"]))
        post.update(source="微观与材料", title="微观&材料应用进展：SiC/石墨烯异质结面内导热")
        scores = semantic.subscription_scores(post, ["材料", "SiC 界面", "界面热导"])
        self.assertEqual(scores, {"SiC 界面": 2})
        post.update(title="微观&材料应用进展：TiO₂ 纳米片的界面堆叠")
        self.assertFalse(semantic.subscription_scores(post, ["材料", "SiC 界面"]))
