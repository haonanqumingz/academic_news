"""Offline backup, rollback and delivery isolation for the desktop edition."""

import asyncio
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx

import mobile_push
import server
from labbrief import personal_backup as backup, store as s
from labbrief.feeds import github_digest
from labbrief.notifications import daily_guides


class BackupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for ctx in (
            patch.multiple(s, DATA=self.home, DB=self.home / "personal.sqlite3", PERSONAL=True, DEMO=False),
            patch.dict(os.environ, LAB_MODE="personal", LAB_DESKTOP_TOKEN="local", LAB_JOBS="0", LAB_SEND="0"),
            patch.object(server, "COOKIE", "lab_personal"),
            patch.object(mobile_push, "_post", side_effect=AssertionError("no external delivery")),
            patch("requests.sessions.Session.request", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        with s.db() as c:
            self.doc = s.put(c, dict(type="paper", title="Local test", doi="10.1234/test"), 1, "manual:1")
            c.execute("INSERT INTO activities VALUES(1,?,'save',?)", (self.doc, s.stamp()))
            c.execute("INSERT INTO research_projects(name,terms) VALUES('local project','[]')")
            c.execute("INSERT INTO paper_projects VALUES(?,1)", (self.doc,))
            c.execute("INSERT INTO journal_subscriptions VALUES('1234-5678','Sample')")
            c.execute("INSERT INTO wx_subs(uid,feed,name,topic) VALUES(1,'test','Example','paper')")
            c.execute("INSERT INTO reading_folder VALUES('old-folder')")
            c.execute("INSERT INTO tokens VALUES('session-secret',1,'session',0)")

    def test_reset_keeps_library_and_can_be_reversed(self):
        with s.db() as c:
            rules = s.rules(c, 1)
            rules["topics"]["paper"]["any"] = ["new topic"]
            s.save_rules(c, 1, rules)
        old = self.snapshot()
        with patch.object(backup, "_snapshot", side_effect=OSError("disk full")), self.assertRaises(OSError):
            backup.reset_subscriptions()
        self.assertEqual(old, self.snapshot())
        name = backup.reset_subscriptions()
        with s.db() as c:
            self.assertEqual(s.rules(c, 1)["topics"]["paper"]["any"], [])
            self.assertEqual(c.execute("SELECT active FROM wx_subs").fetchone()[0], 0)
        now = self.snapshot()
        for table in ("docs", "activities", "research_projects", "journal_subscriptions"):
            self.assertEqual(old[table], now[table])
        backup.restore(name)
        after = self.snapshot()
        for table in ("prefs", "activities", "wx_subs"):
            self.assertEqual(old[table], after[table])

    def test_clean_personal_files_only_and_recover(self):
        from labbrief import desktop_data
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder) / "LabBrief"
            home.mkdir()
            with patch.multiple(s, DATA=home, DB=home / "personal.sqlite3"):
                s.init()
                with s.db() as c:
                    s.put(c, dict(type="paper", title="Example", doi="10.1234/test"), 1, "manual:1")
                name = backup.create()
                other = home / "private.pdf"
                other.touch()
                config = home / "llm/user-1.dpapi"
                config.parent.mkdir(exist_ok=True)
                config.touch()
                desktop_data.clear(home, False)
                self.assertFalse(s.DB.exists() or config.exists())
                self.assertTrue((home / "backups" / name).exists())
                s.init()
                with s.db() as c:
                    self.assertEqual(c.execute("SELECT count(*) FROM docs").fetchone()[0], 0)
                backup.restore(name)
                with s.db() as c:
                    self.assertEqual(c.execute("SELECT count(*) FROM docs").fetchone()[0], 1)
                old = home / "backups/before-2.0.0-20261229-1648/mobile_push"
                old.mkdir(parents=True)
                (old / "user-1.dpapi").touch()
                desktop_data.clear(home, True)
                self.assertFalse((home / "backups").exists() or s.DB.exists())
                self.assertTrue(other.exists())

    def snapshot(self):
        with s.db() as c:
            return {t: [tuple(r) for r in c.execute("SELECT * FROM " + t)] for t in backup.TABLES}

    def change(self):
        with s.db() as c:
            c.execute("DELETE FROM activities")
            c.execute("DELETE FROM research_projects")
            c.execute("DELETE FROM journal_subscriptions")
            c.execute("UPDATE wx_subs SET active=0")
            c.execute("UPDATE reading_folder SET path='new-folder'")
            prefs = s.rules(c, 1)
            prefs["topics"]["paper"]["any"] = ["new topic"]
            s.save_rules(c, 1, prefs)
            c.execute("INSERT INTO mobile_push_history(date,daily,state) VALUES('2026-12-28',1,'accepted')")
            c.execute("INSERT INTO github_weekly_delivery(week,day,state) VALUES('2026-12-28','2026-12-28','accepted')")

    def test_restore_cannot_reenable_automatic_doi_lookups(self):
        with s.db() as c:
            s.save_rules(c, 1, dict(s.rules(c, 1), track_citations=True, find_similar=True))
        name = backup.create()
        with s.db() as c:
            s.save_rules(c, 1, dict(s.rules(c, 1), track_citations=False, find_similar=False))
        backup.restore(name)
        with s.db() as c:
            restored = s.rules(c, 1)
            self.assertFalse(restored["track_citations"] or restored["find_similar"])

    def test_restore_and_undo_recover_data_without_replacing_machine_state(self):
        before = self.snapshot()
        name = backup.create()
        path = backup.directory() / name
        self.assertNotIn(b"session-secret", path.read_bytes())
        with closing(sqlite3.connect(path)) as c:
            tables = {row[0] for row in c.execute("SELECT name FROM sqlite_master")}
            self.assertFalse(tables & {"tokens", "mobile_outbox", "reading_folder", "library_jobs", "wecom_config"})
        self.change()
        later = self.snapshot()
        undo = backup.restore(name)
        self.assertEqual(before, self.snapshot())
        self.assertTrue(backup.inventory()["items"][0]["automatic"])
        with s.db() as c:
            self.assertEqual(c.execute("SELECT path FROM reading_folder").fetchone()[0], "new-folder")
            self.assertEqual(c.execute("SELECT state FROM mobile_push_history").fetchone()[0], "accepted")
            self.assertEqual(c.execute("SELECT state FROM github_weekly_delivery").fetchone()[0], "accepted")
        backup.restore(undo)
        self.assertEqual(later, self.snapshot())

    def test_reject_changed_file_and_arbitrary_paths(self):
        name = backup.create()
        self.change()
        original = self.snapshot()
        (backup.directory() / name).write_bytes(b"not a database")
        for path in (name, "../" + name, str(s.DB), "personal.sqlite3"):
            with self.assertRaises(ValueError):
                backup.restore(path)
        self.assertTrue(backup.inventory()["items"][0]["invalid"])
        self.assertEqual(original, self.snapshot())

    def test_failed_restore_preserves_the_original_even_after_table_deletion(self):
        name = backup.create()
        self.change()
        original = self.snapshot()
        copy = backup._copy

        def fail(src, dst, table):
            if table == "activities" and "backup_info" in backup._schema(src):
                raise sqlite3.OperationalError("failure after delete")
            copy(src, dst, table)

        with patch.object(backup, "_copy", side_effect=fail), self.assertRaises(sqlite3.OperationalError):
            backup.restore(name)
        self.assertEqual(self.snapshot(), original)
        self.assertEqual(len(backup.inventory()["items"]), 2)
        with patch.object(backup, "_snapshot", side_effect=OSError("disk full")), self.assertRaises(OSError):
            backup.restore(name)
        self.assertEqual(self.snapshot(), original)

    def test_does_not_revive_billing_grants_or_replay_guides(self):
        with s.db() as c:
            github_digest.configure(c, weekly=True, repos=[], mobile=True, introductions=True)
        name = backup.create()
        paper = {"id": self.doc, "title": "Already translated", "abstract": "Same abstract"}
        with s.db() as c:
            github_digest.configure(c, weekly=False, repos=[], mobile=False, introductions=False)
            daily_guides.save(c, None, [paper], {self.doc: {"heading": "已有译题", "abstract_zh": "已有译文"}})
            c.execute("INSERT INTO library_auto VALUES(1,1,0,3)")
            c.execute("INSERT INTO library_jobs VALUES('waiting',?, 'waiting')", (self.doc,))
            c.execute("INSERT INTO library_jobs VALUES('attempt',?, 'attempted')", (self.doc,))
        backup.restore(name)
        with s.db() as c:
            self.assertFalse(github_digest.settings(c)["mobile"])
            self.assertFalse(github_digest.settings(c)["introductions"])
            self.assertFalse(c.execute("SELECT 1 FROM library_jobs").fetchone())
            self.assertEqual(c.execute("SELECT last_doc FROM library_auto").fetchone()[0], self.doc)
            self.assertEqual(daily_guides.load(c, None, [dict(paper, id=99)])[99]["heading"], "已有译题")
            self.assertTrue(c.execute("SELECT 1 FROM guide_history WHERE content='attempt'").fetchone())

    async def test_requires_owner_confirmation_idle_jobs_and_no_pending_delivery(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://127.0.0.1:18488", headers={"X-Lab": "1"}) as client:
            self.assertEqual((await client.get("/api/backups")).status_code, 401)
            await client.get("/desktop/start?token=local")
            record = (await client.post("/api/backups", json={})).json()
            self.assertEqual((await client.get("/api/backups")).json()["items"][0]["marked"], 1)
            path = "/api/backups/restore"
            self.assertEqual((await client.post(path, json=record)).status_code, 422)
            self.assertEqual((await client.post(path, json=dict(record, confirm=False))).status_code, 400)
            data = dict(record, confirm=True)
            job = asyncio.get_running_loop().create_future()
            backup.track(job)
            self.assertEqual((await client.post(path, json=data)).status_code, 409)
            job.set_result(None)
            with s.db() as c:
                c.execute("INSERT INTO mobile_outbox(date,authorization,due) VALUES('today','secret','pending')")
            self.assertEqual((await client.post(path, json=data)).status_code, 400)
            self.assertFalse(backup.restoring)
            with s.db() as c:
                c.execute("DELETE FROM mobile_outbox")
            self.assertEqual((await client.post(path, json=data)).status_code, 200)
            self.assertEqual((await client.get("/api/backups")).status_code, 200)
            with patch.object(s, "PERSONAL", False):
                self.assertEqual((await client.get("/api/backups")).status_code, 403)
