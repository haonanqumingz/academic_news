import hashlib
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from labbrief import store as s, updates
from labbrief.zotero import subscriptions as sub, zotero_learning as learning


def profile(*names):
    return dict(terms=[dict(name=n, count=4) for n in names], authors=[], journals=[],
                scope="Cities", collection="CITYPLAN", count=8, limited=False)


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        cfg = patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True)
        cfg.start()
        self.addCleanup(cfg.stop)
        s.init()
        with s.db() as c:
            rules = s.rules(c, 1)
            rules["topics"]["paper"].update(any=["My topic"], exclude=["rainfall"])
            rules["query_terms"] = ["Public topic"]
            s.save_rules(c, 1, rules)
            self.rules = s.rules(c, 1)
        self.watch("review")

    def watch(self, mode):
        with s.db() as c:
            old = dict(profile("Urban planning"), watch=mode)
            c.execute("INSERT OR REPLACE INTO zotero_profile VALUES(1,1,?)", (s.pack(old),))

    def test_weekly_review_does_not_disclose_terms(self):
        with patch.object(learning, "learn", return_value=profile("Urban planning", "Urban", "Coastal zones")) as learn:
            sub.refresh_due()
            sub.refresh_due()
            learn.assert_called_once_with("CITYPLAN")
        with s.db() as c:
            self.assertEqual(s.rules(c, 1), self.rules)
            self.assertEqual(s.search_phrases(c), ["Public topic"])
            self.assertEqual(s.learning_state(c)["active"]["pending"], ["Coastal zones"])

    def test_append_preserves_manual_and_excluded_words(self):
        self.watch("append")
        with patch.object(learning, "learn", return_value=profile("Urban planning", "MY topic", "Coastal zones",
                                                                "rainfall", "annual rainfall", "water", "sk-abcdef01234")):
            sub.refresh_due()
        with s.db() as c:
            self.rules["topics"]["paper"]["any"].append("Coastal zones")
            self.assertEqual(s.rules(c, 1), self.rules)
            self.assertEqual(s.search_phrases(c), ["Public topic"])
            self.assertEqual(sub.changes(c)["added"], ["Coastal zones"])
            self.assertNotIn("sk-abcdef01234", str(s.learning_state(c)["active"]["directions"]))

    def test_late_result_cannot_replace_disabled_profile(self):
        def disable(key):
            with s.db() as c:
                c.execute("UPDATE zotero_profile SET enabled=0")
            return profile("Rural sociology")
        with patch.object(learning, "learn", side_effect=disable) as learn:
            sub.refresh_due()
            sub.refresh_due()
            learn.assert_called_once()
        with s.db() as c:
            self.assertFalse(s.learning_state(c)["enabled"])
            self.assertEqual(s.learning_state(c)["active"]["terms"],profile("Urban planning")["terms"])

    def test_new_terms_survive_quiet_week(self):
        with s.db() as c:
            old = profile("Urban design")
            first = dict(profile("Urban design"), recent=[dict(name="Social housing", count=2)])
            active = sub._update(c, dict(old, watch="review"), first)
            second = sub._update(c, active, profile("Urban design"))
            self.assertEqual(second["pending"], ["Social housing"])
            self.assertEqual(second["directions"][-1]["name"], "Social housing")

    def test_offline_and_paused(self):
        with patch.object(learning, "learn", side_effect=ValueError("offline")) as learn:
            sub.refresh_due()
            sub.refresh_due()
            with s.db() as c:
                self.assertTrue(sub.changes(c)["unavailable"])
                self.assertEqual(s.rules(c, 1),self.rules)
            self.watch("off")
            sub.refresh_due()
            learn.assert_called_once()


class UpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.install = Path(tmp.name)
        self.folder = self.install / ".labbrief-test"
        self.folder.mkdir()
        self.home = self.install / "home"
        self.home.mkdir()
        db = sqlite3.connect(self.home / "personal.sqlite3")
        db.execute("CREATE TABLE prefs(id INTEGER)")
        db.close()
        self.zip = self.folder / "update.zip"
        with zipfile.ZipFile(self.zip, "w") as z:
            for name in updates.FILES:
                (self.install / name).write_bytes(b"old")
                z.writestr(name,b"new")
        self.digest = hashlib.sha256(self.zip.read_bytes()).hexdigest()

    def test_release_routes_and_version(self):
        def data(version):
            name = f"LabBrief-{version}-windows-x64.zip"
            return dict(tag_name="v"+version,draft=False,prerelease=False,assets=[dict(
                digest="sha256:"+self.digest,name=name,state="uploaded",size=150,
                browser_download_url=f"https://github.com/{updates.REPO}/releases/download/v{version}/{name}")])
        info = updates.release(data("2.10.0"))
        self.assertTrue(info["available"])
        self.assertTrue(info["mirror"].endswith(info["github"]))
        self.assertFalse(updates.release(data("2.0.0"))["available"])
        for key,value in [("digest",None),("browser_download_url","https://example.com/file"),("size",0)]:
            wrong=data("2.10.0")
            wrong["assets"][0][key]=value
            with self.assertRaises(ValueError):
                updates.release(wrong)

    def test_reject_hash_and_traversal(self):
        with self.assertRaises(ValueError):
            updates.replace_files(self.folder,self.home,"0"*64)
        with zipfile.ZipFile(self.zip,"a") as z:
            z.writestr("../docs",b"invalid")
        with self.assertRaises(ValueError):
            updates.replace_files(self.folder,self.home,hashlib.sha256(self.zip.read_bytes()).hexdigest())
        self.assertFalse((self.install/"docs").exists())
        self.assertEqual((self.install/"LabBrief.exe").read_bytes(),b"old")

    def test_replace_and_backup(self):
        with patch.object(updates,"start") as launch:
            updates.replace_files(self.folder,self.home,self.digest)
            launch.assert_called_once_with(self.install/"LabBrief.exe")
        backup, = (self.home/"backups").iterdir()
        self.assertTrue((backup/"personal.sqlite3").exists())
        for name in updates.FILES:
            self.assertEqual((self.install/name).read_bytes(),b"new")
            self.assertEqual((backup/name).read_bytes(),b"old")

    def test_failed_launch_preserves_old_program(self):
        with patch.object(updates,"start",side_effect=OSError):
            with self.assertRaises(OSError):
                updates.replace_files(self.folder,self.home,self.digest)
        for name in updates.FILES:
            self.assertEqual((self.install/name).read_bytes(),b"old")
