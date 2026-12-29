"""Offline checks for supplementary WeChat articles in a personal daily edition."""

import datetime as dt
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from labbrief import editions, store as s
from labbrief.recommendations import editor


class WeChatSelection(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", PERSONAL=True, DEMO=False))
        stack.enter_context(patch("labbrief.llm.load_config", return_value=None))
        stack.enter_context(patch("requests.sessions.Session.send", side_effect=AssertionError("offline")))
        stack.enter_context(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        s.init()
        self.c = stack.enter_context(s.db())
        # Exercise legacy built-in sources regardless of a new profile's defaults.
        self.c.execute("DELETE FROM switches WHERE code='topic_search'")
        self.c.execute("UPDATE switches SET enabled=1 WHERE code IN ('wxmat','wxmse','npj')")
        self.today = s.now().date()
        self.pref = s.rules(self.c, 1)
        self.topic = self.pref["topics"]["paper"]
        self.topic.update(clues=True, any=["SiC"], limit=5)
        self.serial = 0

    def paper(self, number=0, title="SiC study"):
        obj = dict(type="paper", title=f"{title} {number}", date=self.today.isoformat(),
                   doi=f"10.1234/test{number}", source="Test Journal")
        return s.put(self.c, obj, 0, "npj")

    def article(self, title, code="wxmat", age=0, **fields):
        self.serial += 1
        obj = dict(topic="paper", type="clue", source=s.SOURCES[code][0] if code in s.SOURCES else "订阅号",
                   date=(self.today - dt.timedelta(days=age)).isoformat(), title=title,
                   url=f"https://mp.weixin.qq.com/s/{self.serial:022d}")
        return s.put(self.c, {**obj, **fields}, int(code.startswith("wx:")), code)

    def picks(self, **options):
        return [x["id"] for x in editor.selection(self.c, 1, self.pref, **options)[0]]

    def test_separate_slots_preferring_distinct_accounts(self):
        self.topic["any"] = ["界面热导", "TBC", "SiC"]
        papers = [self.paper(i, "SiC thermal boundary conductance") for i in range(5)]
        self.article("SiC 色心", "wxmse")
        alternate = self.article("界面热导研究")
        first = self.article("碳化硅的热边界热导")
        second = self.article("界面测量", "wxmse", excerpt="Thermal boundary conductance", evidence="订阅描述")
        rows, rejected = editor.selection(self.c, 1, self.pref)
        self.assertEqual([x["id"] for x in rows], papers[::-1] + [first, second])
        self.assertEqual(rows[-2]["score"], 4)  # TBC and 界面热导 are a single concept.
        self.assertEqual(rows[-1]["score"], 1)
        self.assertEqual(rows[-1]["type"], "clue")
        self.assertTrue(set(rejected).isdisjoint(x["id"] for x in rows))
        pool, _ = editor.candidate_pool(self.c, 1, self.pref)
        self.assertEqual([x["id"] for x in pool], papers[::-1])
        self.assertEqual(self.picks(omit={first}), papers[::-1] + [alternate, second])

    def test_public_sync_preserves_old_links_and_translates_matched_terms(self):
        from labbrief.feeds import wxfeeds

        self.topic["any"] = ["SiC", "thermal management of power devices"]
        self.paper(title="SiC thermal management of power devices")
        link = "https://mp.weixin.qq.com/s/" + "a" * 22
        doc = self.article("金刚石薄膜生长", url=link + "?scene=2", excerpt="功率器件封装热沉")
        saved = s.visible(self.c, 1)[doc]
        rows = [dict(saved, url=link), dict(saved, date=(self.today - dt.timedelta(days=7)).isoformat())]
        fresh = wxfeeds.fresh_posts(self.c, "wxmat", rows)
        self.assertEqual(len(fresh), 1)
        self.assertEqual(s.put(self.c, fresh[0], 0, "wxmat"), doc)
        picks, _ = editor.selection(self.c, 1, self.pref)
        self.assertEqual(picks[-1]["reason"], "功率器件热管理")
        self.assertEqual(picks[-1]["url"], link)

    def test_no_article_only_issue_or_ordinary_clue_as_a_supplement(self):
        one = self.article("SiC 研究进展")
        self.assertEqual(self.picks(), [])
        paper = self.paper()
        self.topic["limit"] = 1
        self.article("新材料制备", "manual", summary="界面热导")
        self.article("无关文章", summary="SiC", authors="界面热导", tags=["SiC"])
        self.article("碳化硅学术交流", url="https://example.org/s/123")
        self.article("碳化硅训练营招募")
        self.assertEqual(self.picks(), [paper, one])

    def test_source_filters_and_explicit_subscriptions(self):
        paper = self.paper()
        public = self.article("SiC 材料研究")
        self.topic["clues"] = False
        self.assertEqual(self.picks(), [paper])
        self.c.execute("INSERT INTO wx_subs(uid,feed,name,topic) VALUES(1,'feed','订阅号','paper')")
        followed = self.article("SiC 研究通讯", "wx:feed")
        self.assertEqual(self.picks(), [paper, followed])
        self.topic.update(clues=True, sources=["Test Journal", s.SOURCES["wxmat"][0]])
        self.assertEqual(self.picks(), [paper, public])
        self.c.execute("UPDATE switches SET enabled=0 WHERE code='wxmat'")
        self.assertEqual(self.picks(), [paper])
        self.topic["sources"] = []
        self.c.execute("INSERT INTO wx_marks VALUES(1,?,1)", (followed,))
        self.assertEqual(self.picks(), [paper])
        self.c.execute("DELETE FROM wx_marks")
        s.activity(self.c, 1, followed, "save")
        self.c.execute("UPDATE wx_subs SET active=0")
        self.assertEqual(self.picks(), [paper])

    def test_seven_calendar_days_and_literal_constraints(self):
        paper = self.paper()
        self.topic.update(must=["SiC"], exclude=["广告"])
        first = self.article("SiC 界面热导实验", age=6)
        other = self.article("SiC 外延材料", summary="广告")
        self.article("SiC 界面热导和器件", age=7)
        self.article("SiC 界面热导计算", age=-1)
        self.article("SiC 界面热导测量", date="")
        self.article("SiC 界面热导分析", date="2026-02-31")
        self.article("碳化硅界面热导", summary="SiC")
        self.article("SiC 界面热导综述", excerpt="含广告")
        # With SiC as the only subscription, equally relevant posts sort by date.
        self.assertEqual(self.picks(), [paper, other, first])

    def test_explicit_post_votes_rank_only_matched_topics_and_never_papers(self):
        self.topic["any"] = ["galaxy evolution", "urban ecology", "protein folding"]
        paper = self.paper(title="Urban ecology")
        dislike = self.article("Urban ecology digest", age=8)
        like = self.article("Galaxy evolution digest", age=8)
        positive = self.article("Galaxy evolution simulations", age=2)
        neutral = self.article("Protein folding structures", age=1)
        negative = self.article("Urban ecology study")
        items = s.visible(self.c, 1)
        self.assertEqual(self.picks(items=items), [paper, negative, neutral])
        items[like]["wxVote"] = 1
        items[dislike]["wxVote"] = -1
        rows = editor.selection(self.c, 1, self.pref, items=items)[0]
        self.assertEqual([x["id"] for x in rows], [paper, positive, neutral])
        self.assertEqual([x["score"] for x in rows], [2, 2.5, 2])
        self.assertIn("同主题推文获好评", rows[1]["reason"])
        self.topic["exclude"] = ["simulations"]
        self.assertEqual(self.picks(items=items), [paper, neutral, negative])
        items[like]["wxVote"] = items[dislike]["wxVote"] = 0
        self.assertEqual(self.picks(items=items), [paper, negative, neutral])

    def test_negative_vote_excludes_duplicate_links_and_not_the_whole_source(self):
        paper = self.paper()
        link = "https://mp.weixin.qq.com/s/" + "Z" * 22
        hidden = self.article("SiC 研究", url=link + "?scene=1")
        self.article("SiC 研究进展", url=link + "?scene=2")
        self.article("SiC 研究！", "wxmse")
        kept = self.article("SiC 计算方法")
        items = s.visible(self.c, 1)
        items[hidden]["wxVote"] = -1
        rows, rejected = editor.selection(self.c, 1, self.pref, items=items)
        self.assertEqual([x["id"] for x in rows], [paper, kept])
        self.assertEqual(rows[-1]["score"], 2)
        self.assertIn("不感兴趣", rejected[hidden])

    def test_canonical_link_title_and_recent_repost_deduplication(self):
        paper = self.paper()
        url = "https://mp.weixin.qq.com/s/" + "A" * 22
        older = self.article("SiC ZnO 异质结构", url=url + "?scene=1")
        self.article("SiC 新型异质结构", url=url + "?scene=2")
        self.article("ＳｉＣ：ZnO异质结构！", "wxmse")
        self.article("SiC 晶格振动")
        recent = self.article("SiC 晶格振动！", "wxmse")
        editions.record(self.c, 1, "daily", s.now() - dt.timedelta(days=1),
                        [s.require_doc(self.c, 1, older)], "web")
        self.assertEqual(self.picks(), [paper, recent])
        self.assertEqual(self.picks(omit={recent}), [paper])

    def test_same_link_with_new_share_parameters_respects_manual_hide(self):
        paper = self.paper()
        url = "https://mp.weixin.qq.com/s/" + "B" * 22
        visible = self.article("SiC 研究", url=url + "?scene=2")
        hidden = self.article("SiC 研究", url=url + "?scene=1")
        self.c.execute("INSERT INTO wx_marks VALUES(1,?,1)", (hidden,))
        self.assertEqual(self.picks(), [paper])
        self.c.execute("DELETE FROM wx_marks")
        rows, _ = editor.selection(self.c, 1, self.pref)
        self.assertEqual([p["url"] for p in rows if p.get("wx")], [url])
        self.assertEqual(len({visible, hidden}), 2)

    def test_cached_curation_cannot_overrule_supplement_filters(self):
        paper = self.paper()
        old = self.article("SiC 旧文", age=8)
        fresh = self.article("SiC 最新进展")
        self.pref["smart_curate"] = True
        picked = {"picked": [{"id": old}, {"id": fresh}, {"id": paper}]}
        with patch.object(editor, "get_curation", return_value=picked):
            self.assertEqual(self.picks(), [paper, fresh])
            self.topic["clues"] = False
            self.assertEqual(self.picks(), [paper])

    def test_no_automatic_article_summary_image_or_model_input(self):
        paper = self.paper()
        old = self.article("SiC 上期推文", age=1)
        fresh = self.article("SiC 本期推文", excerpt="界面热导测量")
        editions.record(self.c, 1, "daily", s.now() - dt.timedelta(days=1),
                        [s.require_doc(self.c, 1, old)], "web")
        self.pref["smart_curate"] = True
        s.save_rules(self.c, 1, self.pref)
        self.c.commit()
        with (patch("labbrief.llm.load_config", return_value={"model": "mock"}),
              patch("labbrief.llm.configured", return_value=True),
              patch("labbrief.feeds.websearch.configured", return_value=False),
              patch.object(editor, "model", return_value=s.pack({"picked": [{"id": paper}]})) as model,
              patch.object(editor, "fetch_article_image", return_value="") as image,
              patch.object(editor, "_prepare_for_summary", side_effect=lambda c, obj, uid: obj) as prepare,
              patch.object(editor, "summarize", return_value={"summary": "导读"}) as summarize):
            self.assertEqual(editor.enrich_user(1, extra_ids=[fresh, old]), 0)
            model.assert_called_once()
            self.assertNotIn("推文", s.pack(model.call_args.args[1]))
            self.assertEqual([call.args[1]["id"] for call in prepare.call_args_list], [paper])
            image.assert_not_called()
            summarize.assert_not_called()
            self.assertEqual(editor.summarize_doc(1, fresh)["summary"], "导读")
            summarize.assert_called_once()

    def test_team_keeps_original_topic_limit(self):
        self.topic.update(limit=1)
        self.paper()
        self.article("SiC 界面热导实验")
        with patch.object(s, "PERSONAL", False):
            self.assertEqual(len(self.picks()), 1)
