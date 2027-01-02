"""The list of files stays current, and what 'backup' does at its end."""

import json
import shutil
import subprocess
import sys
import time

from tests.common import Case, Laptop

REAL = shutil.which("restic") or "restic"
LOCKED = {"RESTIC_PASSWORD": ""}


class Fresh(Case):
    def setUp(self):
        super().setUp()
        self.a.program("keyctl", "exit 1\n")
        self.calls = self.base / "calls"

    def restic(self, action):
        self.a.program("restic", f'echo "$*" >> {self.calls}\n{action}\n')

    def asked(self):
        """How often restic was asked for the snapshots."""
        calls = self.calls.read_text() if self.calls.exists() else ""
        self.calls.unlink(missing_ok=True)
        return calls.count("snapshots")

    def test_another_laptop_made_a_backup(self):
        b = Laptop(self.base, "b", self.repo)
        self.assertIn("none yet", b("status"))
        self.backup()
        self.assertIn("letter.txt", b("find", "letter"))
        b("lock")
        self.a.write("document/news.txt")
        self.backup()
        out = b("find", "news", env=LOCKED)
        self.assertIn("note: locked; using the list of files of 20", out)
        self.assertIn("nothing in the latest backup", out)
        self.assertFalse(self.a.windows.exists())
        out = b("ls", "document/news.txt")
        self.assertIn("backup has changed", out)
        self.assertIn("remote", out)
        found = json.loads(b("status", "--json"))   # and no note
        self.assertEqual(found["latest_from"], "a")

    def test_deleted_files(self):
        self.a.write("old [1]/Trip/plan.txt").write_text("first")
        self.a.write("old [1]/Trip/map.txt")
        self.backup()
        (self.a.home / "old [1]/Trip/plan.txt").write_text("second")
        self.backup()
        shutil.rmtree(self.a.home / "old [1]")
        self.backup()
        self.assertIn("find --old trip", self.a("find", "trip"))
        out = self.a("find", "--old", "trip")
        self.assertRegex(out, r"last in 20\S+ +\S+ B  ~/old \[1\]/Trip/\n")
        self.assertNotIn("plan.txt", out)
        found = json.loads(self.a("find", "--old", "TRIP", "plan", "--json"))
        self.assertEqual([x["path"] for x in found], ["old [1]/Trip/plan.txt"])
        self.assertIn("no deleted", self.a("find", "--old", "letter"))
        self.a("find", "--old", "--remote", "trip", code=2)
        self.a("pull", "--old", code=2)
        self.a("pull", "document", "--old", "--delete", code=2)
        self.assertIn("in no backup", self.a("pull", "nope", "--old", code=1))
        self.a("pull", "old [1]/Trip", "--old", "--to", str(self.base / "x"))
        self.assertEqual((self.base / "x/old [1]/Trip/plan.txt").read_text(),
                         "second")
        self.assertFalse(self.a.has("old [1]"))

    def test_silent_storage(self):
        self.backup()
        self.restic("exec sleep 30")
        start = time.time()
        out = self.a("find", "letter")
        self.assertLess(time.time() - start, 10)
        self.assertIn("no answer from the storage; using the list", out)
        self.assertIn("letter.txt", out)
        self.assertEqual(self.asked(), 1)
        self.assertIn("note: offline; using", self.a("ls"))
        self.assertEqual(self.asked(), 0)       # not for a while
        self.restic(f'exec {REAL} "$@"')
        self.a("pull", "-n")                    # the storage is back
        self.asked()
        self.assertNotIn("note:", self.a("find", "letter"))
        self.assertEqual(self.asked(), 1)
        out = self.a("batch", "--yes", "find letter", "ls", "status")
        self.assertEqual(out.count("letter.txt"), 2)
        self.assertEqual(self.asked(), 1)
        (self.a.home / ".cache/depot/sources.json").unlink()
        self.assertIn("locked: run", self.a("find", "x", env=LOCKED, code=4))
        self.assertIn("locked: run", self.a("status", env=LOCKED))


class End(Case):
    def test_monthly_tidy(self):
        path = self.a.home / ".local/state/depot/state.json"
        config = self.a.home / ".config/depot/config.toml"
        plain = config.read_text()

        def kept():
            return len(json.loads(subprocess.check_output(
                [REAL, "-r", self.repo, "snapshots", "--tag", "home",
                 "--json"], env=self.a.env)))

        def tidied():
            return json.loads(path.read_text())["last_tidy"]
        self.assertNotIn("tidy", self.backup())
        self.assertNotIn("tidy", self.backup())     # only counting
        long_ago = time.time() - 31 * 86400
        path.write_text(json.dumps(json.loads(path.read_text())
                                   | {"last_tidy": long_ago}))
        config.write_text(plain + "keep_daily = 0\n")
        self.assertIn("keep_daily in config.toml is below", self.backup())
        self.assertEqual(kept(), 3)
        config.write_text(plain)
        self.a.program("restic", f"""case " $* " in *" forget "*) exit 1 ;; esac
exec {REAL} "$@"
""")
        self.assertIn("could not be tidied", self.backup())
        self.assertEqual((kept(), tidied()), (4, long_ago))
        (self.a.fake / "restic").unlink()
        self.assertIn("backups removed", self.backup())
        self.assertLess(kept(), 4)
        self.assertGreater(tidied(), long_ago)
        self.assertNotIn("tidy", self.backup())
        self.assertFalse(self.a.windows.exists())

    def test_disk_nearly_full(self):
        code = ("import shutil, sys\nfrom types import SimpleNamespace as N\n"
                "shutil.disk_usage = lambda p: N(total={}, free={})\n"
                "from depot import cli\nsys.exit(cli.main(['{}']))")
        for free, warns in ((149 * 10**9, True), (150 * 10**9, False)):
            for command in ("backup", "status"):
                out = subprocess.check_output(
                    [sys.executable, "-c", code.format(10**12, free, command)],
                    env=self.a.env, cwd=self.a.home, text=True)
                self.assertEqual("only 149.0 GB (14%) free" in out, warns, out)


class GoneFiles(Case):
    def test_many_are_reported_without_a_question(self):
        for i in range(210):
            self.a.write(f"image/trip/{i}.jpg")
            self.a.write(f"image/home/{i}.jpg", "x" * 30)
        self.backup()
        shutil.rmtree(self.a.home / "image/trip")
        out = self.backup()
        self.assertIn("210 files", out)
        self.assertIn("depot offload --remote PATH", out)
        args = ("offload", "--remote", "image/trip")
        self.assertIn("would be kept", self.a(*args, "-n"))
        self.assertIn("now kept", self.a(*args))
        self.assertIn("already offloaded", self.a(*args))
        self.assertIn("in no backup", self.a("offload", "--remote", "nope",
                                             code=1))
        self.a.approved("tidy")
        self.a("pull", "image/trip")
        self.assertTrue(self.a.has("image/trip/7.jpg"))
        self.a.approved("release", "image/trip")
        shutil.rmtree(self.a.home / "image/trip")
        self.assertIn("now kept", self.a(*args))
        tags = subprocess.check_output([REAL, "-r", self.repo, "snapshots"],
                                       env=self.a.env, text=True)
        self.assertNotIn("released", tags)

    def test_most_of_the_backup_gone(self):
        self.backup()
        shutil.rmtree(self.a.home / "video")
        out = self.a("backup", code=5)
        self.assertIn("over half of the backup", out)
        self.a("backup", "--yes")
