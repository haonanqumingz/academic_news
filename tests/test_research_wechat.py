"""Offline attribution and failure checks for the public research indexes."""

import unittest
from unittest.mock import patch

from labbrief.feeds import research_wechat as research

FRIENDS = "scholar-friends-index"
MATERIALS = "computational-materials-index"
LINK = "https://mp.weixin.qq.com/s/"


def news(n, name="学术之友", date="2026/02/03"):
    return (f'<tr><td>原题 {n}</td><td><a href="{LINK}{n:022d}?scene=7">网页链接</a></td>'
            f'<td>{date}</td><td>{name}</td></tr>')


PAPER = f"""<p>[31] Authors. Paper. Journal (2024).
    (<a href="{LINK}{1:022d}"><strong>学术之友</strong></a>，
    <a href="{LINK}{2:022d}">npj计算材料学</a>,
    <a href="{LINK}{3:022d}">计算材料学</a>：二维材料MoS<sub>2</sub>热输运)</p>"""


@patch.object(research.sources, "fetch")
class ResearchWechat(unittest.TestCase):
    def test_jos_only_official_issue_titles_without_inventing_dates(self, get):
        issue = f'<a href="{LINK}{7:022d}?scene=5">半导体学报(英文)2026年第11期目次</a>'
        other = issue.replace(f"{7:022d}", f"{8:022d}").replace("11期", "10期")
        outside = other.replace(f"{8:022d}", f"{9:022d}")
        get.return_value = f"""
          <h2 title="其他目录">其他目录</h2><div class="con-group-item">
            <ul class="item-ul"><li>{outside}</li></ul></div>
          <h2 title="JOS最新目次">JOS最新目次<span><a href="https://example.org">more</a></span></h2>
          <div class="con-group-item ng-scope"><ul class="item-ul">
            <li>{issue}</li><li>{other}</li><li>{issue}</li>
            <li>{outside.replace("目次", "广告")}</li>
            <li>{outside.replace("mp.weixin.qq.com", "example.org")}</li>
            <li>{outside}{other}</li>
          </ul></div>""".encode()
        rows = research.fetch("jos-index")
        self.assertNotIn("jos-index", research.NAMES)
        get.assert_called_once_with("https://lab.semi.ac.cn/info/index.htm")
        self.assertEqual([row["url"] for row in rows], [LINK + f"{n:022d}" for n in (7, 8)])
        self.assertEqual(rows[0], dict(type="clue", topic="paper", source="半导体学报（目次）",
                                       title="半导体学报(英文)2026年第11期目次", date="",
                                       url=LINK + f"{7:022d}", evidence="半导体所官网期刊目录",
                                       index_url=research.JOS))

    def test_jos_does_not_fall_back_to_other_indexes(self, get):
        get.side_effect = [TimeoutError(), PAPER.encode()]
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, "暂无可核对"):
                research.fetch("jos-index")
        self.assertEqual(get.call_count, 2)

    def test_each_account_gets_only_its_own_link(self, get):
        data = {research.ABACUS: (news(4) + news(5, "npj计算材料学") + news(6, date="2026/02/30")).encode(),
                research.XJTU: PAPER.encode()}
        get.side_effect = data.__getitem__
        article, paper = research.fetch(FRIENDS)
        self.assertEqual((article["title"], article["date"], article["index_url"], article["url"]),
                         ("原题 4", "2026-02-03", research.ABACUS, LINK + f"{4:022d}"))
        self.assertEqual(paper["url"], LINK + f"{1:022d}")
        materials, = research.fetch(MATERIALS)
        self.assertEqual(materials["url"], LINK + f"{3:022d}")
        self.assertEqual(materials["source"], "计算材料学")
        self.assertEqual((materials["title"], materials["date"], materials["index_url"]),
                         ("关联主题 · 二维材料MoS2热输运", "", research.XJTU))

    def test_one_source_down_and_unique_latest_ten(self, get):
        get.side_effect = [TimeoutError(), PAPER.encode()]
        self.assertEqual(len(research.fetch(FRIENDS)), 1)
        many = "".join(news(i, date=f"2026/03/{i:02d}") for i in range(1, 13))
        get.side_effect = [(many + many).encode(), TimeoutError()]
        rows = research.fetch(FRIENDS)
        self.assertEqual([row["title"] for row in rows], [f"原题 {i}" for i in range(12, 2, -1)])

    def test_reject_unknown_source_ambiguous_attribution_and_unavailable_indexes(self, get):
        with self.assertRaises(ValueError):
            research.fetch("https://example.org/")
        get.assert_not_called()
        bad = PAPER.replace("[31]", "[31] [32]") + PAPER.replace(LINK, "https://example.org/s/")
        bad += f'<p>[31] <a href="{LINK}{9:022d}">计算材料学</a> 编辑部。(计算材料学：另一消息)</p>'
        get.side_effect = [news(7, "npj计算材料学").encode(), bad.encode(), TimeoutError(), TimeoutError()]
        for _ in range(2):
            with self.assertRaises(ValueError):
                research.fetch(MATERIALS)
