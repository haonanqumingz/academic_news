"""Exercise Zotero v3 metadata conversion with local fixtures only."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import labris
from labbrief import store as s
from labbrief.feeds import sources, websearch
from labbrief.zotero.zotero_record import make_item


class ZoteroRecordTests(unittest.TestCase):
    def test_visible_crossref_paper_with_generated_review(self):
        paper = sources.crossref({
            "DOI": "10.1234/paper",
            "title": ["Original title"],
            "published": {"date-parts": [[2024]]},
            "container-title": ["Journal of Tests"],
            "author": [{"given": "Alice M.", "family": "van den Berg"}, {"name": "李明"}],
            "abstract": "<p>Original abstract.</p>",
        })
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
            s, DATA=Path(tmp), DB=Path(tmp) / "test.sqlite3", DEMO=False, PERSONAL=True,
        ):
            s.init()
            with s.db() as c:
                doc = s.put(c, paper, 0, "crossref")
                obj = s.require_doc(c, 1, doc)
        obj.update(headline="Generated headline", summary="Generated summary", generated=True)
        self.assertEqual(make_item(obj), {
            "itemType": "journalArticle", "title": "Original title", "date": "2024",
            "publicationTitle": "Journal of Tests", "DOI": "10.1234/paper",
            "url": "https://doi.org/10.1234/paper", "abstractNote": "Original abstract.",
            "creators": [
                {"creatorType": "author", "firstName": "Alice M.", "lastName": "van den Berg"},
                {"creatorType": "author", "name": "李明"},
            ],
            "tags": [], "relations": {},
        })

    def test_ris_and_mixed_creator_formats(self):
        ris = (Path(__file__).parents[1] / "examples" / "sample.ris").read_text("utf-8")
        obj = s.clean(next(iter(labris.parse(ris))))
        obj["authors"] += "；王老师; Example Research Consortium; Jane Doe et al."
        item = make_item(obj)
        self.assertEqual(item["date"], "2026-12-09")
        self.assertEqual(item["creators"], [
            {"creatorType": "author", "firstName": "Yang", "lastName": "Xi"},
            {"creatorType": "author", "firstName": "Zhiqiang", "lastName": "Tian"},
            {"creatorType": "author", "name": "王老师"},
            {"creatorType": "author", "name": "Example Research Consortium"},
            {"creatorType": "author", "firstName": "Jane", "lastName": "Doe"},
        ])

    def test_arxiv_without_fabricated_doi_or_day(self):
        item = make_item(dict(
            title="Preprint", type="paper", journal="arXiv:2401.00234", preprint=True,
            url="https://arxiv.org/abs/2401.00234", date="2024-01", excerpt="Abstract", evidence="论文摘要",
        ))
        self.assertEqual(item["itemType"], "preprint")
        self.assertEqual(item["repository"], "arXiv")
        self.assertEqual(item["archiveID"], "arXiv:2401.00234")
        self.assertEqual(item["date"], "2024-01")
        self.assertNotIn("publicationTitle", item)
        self.assertNotIn("DOI", item)
        self.assertNotIn("date", make_item(dict(title="No date", type="paper", date="2025-02-29")))
        doi = "10.48550/arxiv.2401.00234"
        by_doi = make_item(dict(title="Preprint", type="paper", doi=doi))
        self.assertEqual(by_doi["archiveID"], "arXiv:2401.00234")
        self.assertEqual(by_doi["DOI"], doi)

    def test_web_search_is_not_a_source_of_journal_dates_or_abstracts(self):
        hit = websearch._normalize_result({
            "url": "https://nature.com/articles/example", "title": "A journal result",
            "content": "A search snippet", "dateLastCrawled": s.now().date().isoformat(),
        }, "bocha")
        hit["evidence"] = "论文摘要"  # Legacy label on long snippets.
        item = make_item(hit)
        self.assertNotIn("date", item)
        self.assertNotIn("publicationTitle", item)
        self.assertNotIn("abstractNote", item)
        enriched = make_item(dict(
            hit, source="OpenAlex", excerpt="Verified abstract", origins=[{"name": hit["source"]}],
        ))
        self.assertEqual(enriched["abstractNote"], "Verified abstract")
        self.assertNotIn("date", enriched)
        self.assertNotIn("publicationTitle", enriched)

    def test_wechat_retains_article_identifiers_and_omits_session_data(self):
        url = "https://mp.weixin.qq.com/s?__biz=flag&mid=20&idx=1&sn=abc"
        private_url = url + "&pass_ticket=secret"
        item = make_item(dict(type="clue", title="Example", url=private_url))
        self.assertEqual(item["url"], url)
        with self.assertRaises(ValueError):
            make_item(dict(type="clue", title="Source " + private_url))

    def test_wechat_and_webpages_are_not_the_papers_they_mention(self):
        clue = dict(
            title="报道", type="clue", topic="paper", source="某公众号",
            candidates=["10.1234/paper"], url="https://mp.weixin.qq.com/s/abc", excerpt="报道摘录",
            summary="生成解读", evidence="转载索引 · 转载日期", date="2026-10-11",
        )
        item = make_item(clue)
        self.assertEqual(item["itemType"], "webpage")
        self.assertEqual(item["websiteTitle"], "某公众号")
        self.assertEqual(item["url"], clue["url"])
        for field in ("date", "abstractNote", "DOI", "extra", "notes"):
            self.assertNotIn(field, item)
        news = make_item(dict(type="ai", title="News", source="News site", date="2026-10-11"))
        self.assertEqual(news["itemType"], "webpage")
        self.assertEqual(news["date"], "2026-10-11")

    def test_private_annotations_credentials_and_paths_are_never_copied(self):
        for url in (
            r"C:\Users\Alice\secret.pdf", "file:///private/secret.pdf",
            "http://127.0.0.1:1234/secret", "http://workstation.local/secret",
            "https://user:secret@example.org/a", "https://example.org/?access_token=secret",
            "https://example.org/a?X-Amz-Signature=secret", "https://example.org/a/token/secret",
        ):
            with self.subTest(url=url):
                item = make_item(dict(
                    type="paper", title="Original title", private=True, doi="10.1234/abc", url=url,
                    evidence="个人摘录", excerpt="secret note", summary="secret summary", tags=["secret"],
                    origins=[{"url": url}], image=url, index_url=url,
                ))
                self.assertEqual(item["url"], "https://doi.org/10.1234/abc")
                self.assertNotIn("secret", json.dumps(item))
                with self.assertRaises(ValueError):
                    make_item(dict(type="clue", title=url, url=url))
