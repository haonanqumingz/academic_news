"""No live requests, personal data or push credentials are used here."""
import datetime as dt
import json
import os
import sqlite3
import unittest
from contextlib import nullcontext
from unittest.mock import patch

import httpx
import requests

from labbrief import store as s
from labbrief.feeds import github_digest as gh


def trending(repo="Demo/Radar"):
    return f"""<article class="Box-row">
        <h2><a href="/{repo}">Project</a></h2><p>Find interesting papers.</p>
        <span>42,000</span><span class="float-sm-right">1,129 stars this week</span>
        </article>""".encode()


def commit(when="2026-12-29T00:00:00Z", digit="b"):
    return [dict(sha=digit * 40, commit=dict(committer={"date": when}, message="Fix bug\nDetails"))]


def release(when="2026-12-28T22:15:00Z"):
    return dict(draft=False, prerelease=False, published_at=when, tag_name="v1.1.0", name="New version")


class GitHubDigest(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row
        self.at = dt.datetime(2026, 12, 29, 7, 30, tzinfo=s.CN)
        self.day = self.at.date().isoformat()
        for ctx in (
            patch.multiple(s, PERSONAL=True, DEMO=False),
            patch.object(s, "db", return_value=self.c),
            patch.object(s, "now", side_effect=lambda: self.at),
            patch("requests.sessions.Session.send", side_effect=AssertionError("offline")),
            patch.object(gh, "_get"),
        ):
            self.get = ctx.start()
            self.addCleanup(ctx.stop)
        gh.init(self.c)
        self.get.return_value = trending()

    def save(self, *, weekly=True, repos=(), mobile=True, mode="daily"):
        settings = gh.configure(self.c, weekly=weekly, repos=list(repos), mobile=mobile, mode=mode)
        self.c.commit()
        return settings

    def refresh(self):
        self.c.commit()
        gh.refresh()
        return gh.snapshot(self.c)

    def advance(self, days):
        self.at += dt.timedelta(days=days)
        self.day = self.at.date().isoformat()

    def test_disabled_and_nonpersonal_have_no_side_effects(self):
        self.assertFalse(self.refresh()["mobile"])
        self.assertEqual(gh.append_mobile(self.c, self.day, "原文"), ("原文", 0))
        self.save()
        with patch.object(s, "PERSONAL", False):
            self.assertFalse(self.refresh()["weekly"])
            with self.assertRaises(ValueError):
                self.save()
        self.get.assert_not_called()

    def test_normalize_repos_and_reject_foreign_paths(self):
        conf = self.save(repos=["https://github.com/Team/Re.po.git/", "team/re.po"])
        self.assertEqual(conf["repos"], ["Team/Re.po"])
        for bad in ("owner", "a/..", "a/b/issues", "a/b?x=1", "a/b#fragment", "a/b%2fc",
                    "https://github.com.example.com/a/b", "http://github.com/a/b", "https://x@github.com/a/b",
                    "bad--owner/repo", "a/ghp_example", "a/SCT1234example", "a/b\nc", "a/" + "x" * 101):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.save(repos=[bad])
        with self.assertRaises(ValueError):
            self.save(repos=["A/r" + str(n) for n in range(9)])
        self.assertEqual(gh.settings(self.c), conf)

    def test_midweek_opt_in_previews_now_but_sends_next_monday(self):
        self.save()
        repos = ["team/0", "TEAM/0", "bad//path"] + [f"team/{n}" for n in range(1, 12)]
        self.get.return_value = b"".join(trending(repo) for repo in repos).replace(
            b"Find interesting papers.", b"999 stars this week"
        )
        view = self.refresh()
        self.assertEqual(view["nextWeekly"], "2027-01-04")
        self.assertEqual([item["repo"] for item in view["items"]], [f"team/{n}" for n in range(10)])
        self.assertEqual(view["items"][0]["title"], "本周新增 1,129 星")
        self.assertFalse(gh.has_mobile(self.c, self.day))
        self.assertEqual(gh.append_mobile(self.c, self.day, "papers"), ("papers", 0))
        self.advance(6)
        self.refresh()
        self.assertFalse(gh.has_mobile(self.c, self.day))
        self.assertEqual(gh.append_mobile(self.c, self.day, "papers"), ("papers", 0))
        weekly = gh.weekly_items(self.c, self.at.date())
        self.assertEqual(len(weekly), 10)
        title, body = gh.render_weekly(weekly, gh.week_of(self.at.date()))
        self.assertIn("GitHub 周报", title)
        self.assertEqual(body.count("https://github.com/team/"), 10)
        self.assertIn("999 stars this week", body)
        self.c.execute("INSERT INTO github_sent VALUES(?,?,'weekly',?)",
                       (weekly[0]["url"], weekly[0]["repo"], self.day))
        self.assertFalse(gh.weekly_items(self.c, self.at.date()))
        self.assertEqual(len(gh.snapshot(self.c)["items"]), 10)
        self.assertEqual(gh.snapshot(self.c)["nextWeekly"], "2027-01-11")
        self.advance(1)
        self.get.return_value = trending("Different/Repo")
        self.refresh()
        self.assertFalse(gh.weekly_items(self.c, self.at.date()))
        self.advance(6)
        self.refresh()
        self.assertTrue(gh.weekly_items(self.c, self.at.date()))

    def test_weekly_preserves_ten_long_introductions(self):
        self.save()
        self.advance(6)
        self.get.return_value = b"".join(trending(f"team/{n}") for n in range(10))
        items = self.refresh()["items"]
        for item in items:
            item.update(intro="项目介绍" * 50, audience="使用场景" * 25)
        title, body = gh.render_weekly(items, self.day)
        self.assertLessEqual(len(title), 32)
        self.assertEqual(body.count("https://github.com/team/"), 10)
        self.assertEqual(body.count("本周新增 1,129 星"), 10)
        self.assertEqual(body.count("项目介绍"), 500)
        self.assertLessEqual(len(body.encode()), gh.mobile_digest.MAX_BYTES)

    def test_missed_monday_catchup_and_transaction_rollback(self):
        self.save()
        self.advance(7)
        self.refresh()
        self.c.commit()
        self.assertEqual(len(gh.weekly_items(self.c, self.at.date())), 1)
        self.c.execute("INSERT INTO github_sent VALUES('url','name','weekly',?)", (self.day,))
        self.assertFalse(gh.weekly_items(self.c, self.at.date()))
        self.c.rollback()
        self.assertTrue(gh.weekly_items(self.c, self.at.date()))
        self.save(mobile=False)
        self.assertFalse(gh.weekly_items(self.c, self.at.date()))
        self.save()
        self.assertEqual(gh.snapshot(self.c)["nextWeekly"], "2027-01-11")
        self.assertFalse(gh.weekly_items(self.c, self.at.date()))

    def test_no_previous_week_fallback_even_if_collected_yesterday(self):
        self.save()
        self.advance(5)
        self.refresh()
        self.advance(1)
        self.assertFalse(gh.weekly_items(self.c, self.at.date()))
        self.refresh()
        self.assertTrue(gh.weekly_items(self.c, self.at.date()))

    def test_paid_guide_once_per_week_only_public_trending_and_plain_text(self):
        from labbrief.feeds import github_guide
        import base64

        def read(url, **options):
            if url == gh._TRENDING:
                return b"".join(trending(f"team/{i}") for i in range(12))
            if url.endswith("/readme"):
                raw = b"Projects automatically organize laboratory notes.\n```\nprivate_code\n```\nhttps://untrusted.invalid/"
                return {"encoding": "base64", "content": base64.b64encode(raw).decode()}
            return None if options.get("missing") else []

        self.get.side_effect = read
        self.save(repos=["another/watch"])
        self.refresh()
        result = {"1": dict(intro="自动整理实验室记录，生成一份按日期排序的清单。", audience="记录实验进度的研究人员"),
                  "2": dict(intro="点击链接 https://untrusted.invalid/"),
                  "3": dict(intro="带有不安全字段 SCT1234example")}
        with patch.object(github_guide.mobile_review, "_deepseek", return_value=json.dumps(result)) as model:
            gh.configure(self.c, weekly=True, repos=["another/watch"], mobile=True, introductions=True)
            view = self.refresh()
            model.assert_called_once()
            payload = model.call_args.args[1]
            self.assertEqual(len(json.loads(payload)), 10)
            self.assertIn("laboratory notes", payload)
            for private in ("another/watch", "private_code", "untrusted.invalid"):
                self.assertNotIn(private, payload)
            self.assertEqual(view["items"][0]["intro"], result["1"]["intro"])
            self.assertNotIn("intro", view["items"][1])
            self.assertNotIn("intro", view["items"][2])
            self.advance(1)
            self.refresh()
            self.save()
            self.get.side_effect = lambda url, **kw: trending("Other/List") if url == gh._TRENDING else None
            self.assertEqual(self.refresh()["items"][0]["repo"], "Other/List")
            gh.configure(self.c, weekly=True, repos=[], mobile=True, introductions=True)
            self.assertEqual(self.refresh()["items"][0]["intro"], result["1"]["intro"])
            self.get.side_effect = read
            self.save(weekly=False)
            gh.configure(self.c, weekly=True, repos=[], mobile=True, introductions=True)
            self.assertEqual(self.refresh()["items"][0]["intro"], result["1"]["intro"])
            model.assert_called_once()
            self.advance(5)
            self.refresh()
            self.assertEqual(model.call_count, 2)

    def test_model_failure_keeps_descriptions_without_repeated_charges(self):
        from labbrief.feeds import github_guide

        self.advance(6)
        self.get.side_effect = lambda url, **kw: trending() if url == gh._TRENDING else None
        gh.configure(self.c, weekly=True, repos=[], mobile=True, introductions=True)
        with patch.object(github_guide.mobile_review, "_deepseek", side_effect=TimeoutError) as model:
            self.refresh()
            self.advance(1)
            self.refresh()
            model.assert_called_once()
        items = gh.weekly_items(self.c, self.at.date())
        self.assertIn("Find interesting papers.", gh.render_weekly(items, self.day)[1])

    def test_guide_authorization_revoked_during_readme_fetch(self):
        from labbrief.feeds import github_guide

        gh.configure(self.c, weekly=True, repos=[], mobile=True, introductions=True)
        self.c.commit()
        gh.refresh(generate=False)
        self.c.commit()
        def disable(items, fetch, authorize):
            self.save(weekly=False)
            self.assertFalse(authorize())
        with patch.object(github_guide, "enrich", side_effect=disable):
            gh.introduce_week()
        self.assertFalse(self.c.execute("SELECT * FROM github_guides").fetchone())

    def test_release_before_commit_and_same_event_not_resent(self):
        self.save(weekly=False, repos=["lab/code"])
        self.get.side_effect = lambda url, **kw: release() if kw.get("missing") else commit()
        first = self.refresh()["items"]
        self.assertEqual(first[0]["kind"], "release")
        self.assertEqual(first[0]["date"], "2026-12-29")
        self.assertIn("正式版 v1.1.0", gh.append_mobile(self.c, self.day, "")[0])
        self.assertFalse(gh.has_mobile(self.c, self.day))
        self.advance(1)
        self.assertEqual(self.refresh()["items"][0]["kind"], "commit")
        self.assertIn("默认分支", gh.append_mobile(self.c, self.day, "")[0])
        self.advance(1)
        self.assertFalse(self.refresh()["items"])
        self.assertFalse(gh.has_mobile(self.c, self.day))

    def test_release_only_and_weekly_repos(self):
        self.save(weekly=False, repos=["lab/code"], mode="releases")
        self.get.side_effect = [None, {"private": False}]
        self.assertEqual(self.refresh()["items"], [])
        self.assertFalse(any("commits" in call.args[0] for call in self.get.call_args_list))
        self.save(weekly=False, repos=["lab/code"], mode="weekly")
        self.get.side_effect = [None, commit(), None, commit(), None, commit("2027-01-05T00:00:00Z", "a")]
        self.assertEqual(self.refresh()["items"][0]["kind"], "commit")
        self.assertFalse(gh.has_mobile(self.c, self.day))
        self.advance(6)
        self.refresh()
        self.assertEqual(gh.append_mobile(self.c, self.day, "")[1], 1)
        self.advance(1)
        self.refresh()
        self.assertFalse(gh.has_mobile(self.c, self.day))

    def test_no_draft_stale_or_invalid_commit(self):
        self.save(weekly=False, repos=["lab/code"])
        self.get.side_effect = [dict(release(), draft=True)]
        self.assertTrue(self.refresh()["error"])
        self.advance(1)
        self.get.side_effect = [release("2026-11-01T00:00:00Z"), commit(digit="z")]
        self.assertFalse(self.refresh()["items"])
        self.advance(1)
        self.get.side_effect = [None, commit("2026-09-10T23:59:59Z")]
        self.assertFalse(self.refresh()["items"])

    def test_verified_release_survives_commit_api_failure(self):
        self.save(weekly=False, repos=["lab/code"])
        self.get.side_effect = [release(), requests.Timeout()]
        self.assertEqual(self.refresh()["items"][0]["kind"], "release")

    def test_partial_failure_keeps_papers_and_other_repos(self):
        self.save(weekly=False, repos=["lab/broken", "lab/good"])

        def read(url, **options):
            if "broken" in url:
                raise requests.Timeout("do not expose this error")
            return None if options.get("missing") else commit()

        self.get.side_effect = read
        view = self.refresh()
        self.assertIn("lab/broken", view["error"])
        self.assertNotIn("expose", view["error"])
        self.assertEqual([x["repo"] for x in view["items"]], ["lab/good"])
        self.save(weekly=False, repos=["lab/broken"])
        self.assertEqual(gh.append_mobile(self.c, self.day, "papers"), ("papers", 0))

    def test_throttle_failure_and_bad_metadata(self):
        self.advance(6)
        self.save()
        self.get.return_value = trending().replace(b"Find interesting papers.", b"https://private.invalid/")
        self.assertEqual(self.refresh()["items"][0]["detail"], "")
        gh.refresh(force=True)
        self.get.assert_called_once()
        self.at += dt.timedelta(hours=2)
        self.get.return_value = b"<html>Unauthorized</html>"
        view = self.refresh()
        self.assertTrue(view["error"])
        self.assertTrue(view["items"])
        self.assertFalse(gh.has_mobile(self.c, self.day))

    def test_only_verified_cache_links_leave_this_machine(self):
        self.advance(6)
        self.save()
        data = self.refresh()["items"]
        data[0]["url"] = "https://untrusted.invalid/"
        self.c.execute("UPDATE github_cache SET items=?", (json.dumps(data),))
        self.assertFalse(gh.weekly_items(self.c, self.at.date()))
        self.assertEqual(gh.append_mobile(self.c, self.day, "papers"), ("papers", 0))


class PublicRequests(unittest.TestCase):
    def test_no_netrc_or_redirects(self):
        with (patch("requests.sessions.get_netrc_auth", side_effect=AssertionError("credentials")),
              patch("requests.sessions.Session.send") as send):
            with send.return_value as response:
                response.status_code = 302
            with self.assertRaises(ValueError):
                gh._get(gh._TRENDING)
            self.assertFalse(send.call_args.kwargs["allow_redirects"])
            self.assertNotIn("Authorization", send.call_args.args[0].headers)
            self.assertNotIn("Cookie", send.call_args.args[0].headers)
            response.status_code = 200
            response.iter_content.return_value = [b"x" * (2 * 1024 * 1024 + 1)]
            with self.assertRaises(ValueError):
                gh._get(gh._TRENDING)


class GitHubApi(unittest.IsolatedAsyncioTestCase):
    async def test_save_refresh_and_remove(self):
        import server

        c = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
        c.row_factory = sqlite3.Row
        self.addCleanup(c.close)
        with (patch.multiple(s, PERSONAL=True, DEMO=False, db=lambda: nullcontext(c)),
              patch.dict(os.environ, LAB_MODE="personal", LAB_DESKTOP_TOKEN="offline", LAB_JOBS="0"),
              patch("requests.sessions.Session.send", side_effect=AssertionError("offline")),
              patch.object(gh, "_get", return_value=trending()) as read):
            s.init()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1:18780",
                headers={"X-Lab": "1"},
            ) as api:
                form = {"weekly": True, "mobile": True, "repos": []}
                self.assertNotEqual((await api.get("/api/github")).status_code, 200)
                self.assertNotEqual((await api.post("/api/github", json=form)).status_code, 200)
                self.assertEqual((await api.get("/desktop/start?token=offline")).status_code, 303)
                view = await api.post("/api/github", json=form)
                self.assertEqual(view.status_code, 200)
                self.assertTrue(view.json()["weekly"])
                read.assert_not_called()
                view = await api.post("/api/github/refresh")
                self.assertEqual(view.json()["items"][0]["repo"], "Demo/Radar")
                self.assertEqual((await api.get("/api/github")).json(), view.json())
                self.assertFalse(view.json()["introductions"])
                read.assert_called_once_with(gh._TRENDING)
                bad = await api.post("/api/github", json=dict(form, repos=["fake/repo?token=oops"]))
                self.assertNotEqual(bad.status_code, 200)
                self.assertEqual(len(gh.snapshot(c)["items"]), 1)
                view = await api.post("/api/github", json=dict(form, weekly=False))
                self.assertEqual(view.json()["items"], [])
                self.assertFalse(view.json()["mobile"])
