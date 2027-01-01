"""Ways to lose data, and what needs the user's own approval."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time

from tests.common import Case, Laptop

REAL = shutil.which("restic") or "restic"
LOCAL = ".local/share/depot"


class Offload(Case):
    def during(self, command, action):
        """Run a shell action right after a certain restic command."""
        self.a.program("restic", f"""{REAL} "$@"
code=$?
case " $* " in *" {command} "*) {action} ;; esac
exit $code
""")

    def test_file_created_during_upload(self):
        new = self.a.home / "video/project/new.mov"
        self.during("pending,at=video/project", f"echo late > '{new}'")
        out = self.a.approved("offload", "video/project", "--yes",
                              "--drop-skipped", code=1)
        self.assertIn("new.mov", out)
        self.assertTrue(new.exists())
        self.assertTrue(self.a.has("video/project/raw.mov"))

    def test_file_created_at_the_last_moment(self):
        new = self.a.home / "video/project/new.mov"
        self.during("tag", f"[ -e '{new}' ] || echo late > '{new}'")
        self.a("offload", "video/project", "--yes", code=1)
        self.assertTrue(new.exists())
        self.assertTrue(self.a.has("video/project/raw.mov"))
        self.assertIn("offloaded:         none", self.a("status"))
        self.a.program("restic", f'exec {REAL} "$@"\n')
        self.a("offload", "video/project", "--yes")
        self.assertFalse(self.a.has("video/project"))
        self.a("pull", "video/project")
        self.assertEqual(new.read_text(), "late\n")

    def test_skipped_files_need_approval(self):
        self.a.write("code/app/main.py")
        self.a.write("code/app/node_modules/x.js")
        args = ("offload", "code/app", "--yes", "--drop-skipped")
        self.a(*args, code=4)
        self.assertTrue(self.a.has("code/app/main.py"))
        self.a.approved(*args)
        self.assertIn("node_modules", self.a.windows.read_text())
        self.assertFalse(self.a.has("code/app"))

    def test_files_only_in_the_backup_are_pointed_out(self):
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        b("pull", "video/project/raw.mov")
        for args in (("-n",), ("--yes",)):
            out = b("offload", "video/project", *args)
            self.assertIn("also has 1 file ", out)
            self.assertIn("offload --remote", out)
        self.assertIn("warnings:          none", b("status"))
        b("offload", "--remote", "video/project")
        b("pull", "video/project/raw.mov")
        self.assertNotIn("note:", b("offload", "video/project", "-n"))
        b("offload", "video/project", "--yes")
        self.assertIn("already offloaded", b("offload", "video/project"))
        (self.a.home / "document/letter.txt").unlink()
        self.assertIn("offload --remote", self.a(
            "offload", "document/letter.txt", "--yes", code=1))

    def test_cut_while_clearing(self):
        """Killed after the folder was moved, before it was checked."""
        late = self.a.home / "video/project/late.txt"
        self.during("--add offload", f"echo late > '{late}'")
        code = ("import os, sys\nfrom depot import cli, local\n"
                "real = local.move_aside\n"
                "local.move_aside = lambda rel: (real(rel), os._exit(9))\n"
                "cli.main(sys.argv[1:])")
        args = ("offload", "video/project", "--yes")
        out = subprocess.run([sys.executable, "-c", code, *args],
                             env=self.a.env, cwd=self.a.home)
        self.assertEqual(out.returncode, 9)
        self.assertFalse(late.exists())
        self.a.program("restic", f'exec {REAL} "$@"\n')
        self.assertIn("no backup", self.a("status"))
        self.assertIn("put back", self.a(*args, "-n", code=1))
        self.assertIn("put back", self.a(*args))
        self.assertIn("warnings:          none", self.a("status"))
        self.a("pull", "video/project")
        self.assertEqual(late.read_text(), "late\n")

    def test_read_only_folder(self):
        self.a.write("go/mod/x")
        (self.a.home / "go/mod").chmod(0o555)
        self.a("offload", "go", "--yes")
        self.assertFalse(self.a.has("go"))
        self.assertIn("warnings:          none", self.a("status"))

    def test_folder_known_only_from_an_offload(self):
        self.a("offload", "video/project", "--yes")
        shutil.rmtree(self.a.home / "video")
        self.backup()
        self.assertIn("video/", self.a("ls"))

    def test_partly_fetched_is_still_listed(self):
        self.a("offload", "video/project", "--yes")
        self.a("pull", "video/project/cut")
        self.backup()
        found = json.loads(self.a("status", "--json"))["offloaded"]
        self.assertEqual(found, [{"path": "video/project", "files": 2,
                                  "missing": 1}])


class Pull(Case):
    def test_own_access_is_never_replaced(self):
        key = ".config/depot/credentials"
        self.a.write(key, "AWS_ACCESS_KEY_ID=revoked\n")
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        b.write(key, "AWS_ACCESS_KEY_ID=current\n")
        conf = (b.home / ".config/depot/config.toml").read_text()
        for args in (["pull", "--delete", "--yes"], ["pull", "--yes"],
                     ["pull", ".config", "--yes"],
                     ["pull", ".config", "--delete", "--yes"]):
            b(*args)
            self.assertIn("current", (b.home / key).read_text(), args)
            self.assertEqual(
                (b.home / ".config/depot/config.toml").read_text(), conf)
        self.assertTrue(b.has("document/letter.txt"))
        b("backup")

    def test_folder_part_restores_in_place(self):
        self.a.write(".config/app/set[1].conf", "one")
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        b("pull", ".config")
        self.assertEqual((b.home / ".config/app/set[1].conf").read_text(),
                         "one")

    def test_other_type_goes_to_trash(self):
        self.a.write("document/thing/part", "folder")
        self.backup()
        for args in (["pull", "document"], ["pull", "--delete"]):
            b = Laptop(self.base, "b", self.repo)
            b.write("document/thing", "my file")
            self.assertIn("document/thing", b(*args, code=5))
            b(*args, "--yes")
            self.assertTrue(b.has("document/thing/part"))
            kept = list((b.home / LOCAL / "trash").rglob("thing"))
            self.assertEqual([p.read_text() for p in kept], ["my file"])
            shutil.rmtree(b.home)

    def test_folder_where_a_file_was(self):
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        b.write("document/letter.txt/inside", "mine")
        b("pull", "--delete", "--yes")
        self.assertEqual((b.home / "document/letter.txt").read_text(), "one")
        kept = list((b.home / LOCAL / "trash").rglob("inside"))
        self.assertEqual(len(kept), 1)

    def test_older_local_version_is_kept(self):
        self.backup()
        letter = self.a.write("document/letter.txt", "older, on purpose")
        os.utime(letter, (5, 5))
        self.a("pull", "document", code=5)
        self.assertEqual(letter.read_text(), "older, on purpose")
        self.a("pull", "document", "--yes")
        self.assertEqual(letter.read_text(), "one")
        self.assertIn("/trash", self.a("status"))


class Interrupted(Case):
    def test_pull_is_cut(self):
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        # Leaves a file as a killed restic does: full size, wrong content.
        b.program("restic", f"""{REAL} "$@"
code=$?
[ "$1" = restore ] || exit $code
f=$(find "$4" -name raw.mov)
printf %5000s x > "$f"
exit 137
""")
        self.a.write("document/letter.txt", "one")
        b.write("document/letter.txt", "mine")
        os.utime(b.home / "document/letter.txt", (5, 5))
        for args in (["pull", "--yes", "video"], ["pull", "--yes", "--delete"],
                     ["pull", "--at", time.strftime("%Y-%m-%d"), "video"]):
            b(*args, code=1)
            self.assertFalse(b.has("video"))
            self.assertFalse(b.has("restored"))
            self.assertEqual(
                (b.home / "document/letter.txt").read_text(), "mine")
        self.assertIn("incoming", b("status"))
        b.program("restic", f'exec {REAL} "$@"\n')
        b("pull", "video")
        raw = b.home / "video/project/raw.mov"
        self.assertEqual(raw.read_text(), "r" * 5000)
        b("pull", "--delete", "--yes")
        b("pull", "--at", time.strftime("%Y-%m-%d"), "video", "--to", "old")
        old = b.home / "old/video/project/raw.mov"
        self.assertEqual(old.read_text(), "r" * 5000)
        self.assertEqual(list((b.home / LOCAL / "incoming").iterdir()), [])

    def test_killed_caller(self):
        code = ("import os,time; from depot import consent as c\n"
                "if c.private_terminal() is None:\n"
                "    print('up', flush=True); time.sleep(1)\n"
                "    try: c.go_on()\n"
                "    except c.DepotError: print('stopped', flush=True)\n")
        job = subprocess.Popen([sys.executable, "-c", code], text=True,
                               env=self.a.env, stdout=subprocess.PIPE)
        with job.stdout as out:
            self.assertEqual(out.readline(), "up\n")
            job.kill()
            job.wait()
            self.assertEqual(out.read(), "stopped\n")

    def test_unlock_expires_during_upload(self):
        # The cached passphrase can be read once, then it is gone.
        used = self.base / "used"
        self.a.program("keyctl", f"""case "$1" in
    search) [ ! -e {used} ] && echo 1 ;;
    pipe) touch {used}; printf 'test passphrase, not real' ;;
esac
""")
        self.a("backup", env={"RESTIC_PASSWORD": ""})
        self.assertIn("document/letter.txt", self.a.remote())

    def test_cut_before_state_was_written(self):
        self.backup()
        state = self.a.home / ".local/state/depot/state.json"
        for text in ("", '{"base": "other"}'):
            state.write_text(text)
            self.backup()
        for name in (self.a.home / ".cache/depot/index").iterdir():
            name.write_bytes(b"")
        self.backup()

    def test_dead_lock_is_removed(self):
        self.backup()
        job = subprocess.Popen(
            [REAL, "-r", self.repo, "backup", "--stdin"], env=self.a.env,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        for _ in range(100):
            if any((self.repo / "locks").iterdir()):
                break
            time.sleep(0.1)
        job.send_signal(signal.SIGKILL)
        job.wait()
        job.stdin.close()
        self.assertTrue(any((self.repo / "locks").iterdir()))
        self.assertNotIn("another depot", self.a.approved("tidy"))

    def test_waits_for_another_command(self):
        self.backup()
        other = subprocess.Popen(
            [REAL, "-r", self.repo, "backup", "--stdin"], env=self.a.env,
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        for _ in range(100):
            if any((self.repo / "locks").iterdir()):
                break
            time.sleep(0.1)
        job = subprocess.Popen(
            [sys.executable, "-m", "depot", "check"], env=self.a.env,
            cwd=self.a.home, text=True, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE)
        for line in job.stderr:     # restic says that it is locked first
            if "waiting up to 2 minutes" in line:
                break
        else:
            self.fail("no message")
        other.stdin.write(b"x")
        other.stdin.close()
        other.wait()
        job.communicate(timeout=60)
        self.assertEqual(job.returncode, 0)


class Deletions(Case):
    def test_new_master_is_always_asked(self):
        self.a.write("image/1.jpg")
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        b("pull", "document")
        b("master", "--yes")
        self.assertIn("image", b("backup", code=5))
        self.assertIn("image/1.jpg", b.remote())
        b("backup", "--yes")
        b.write("document/new.txt")
        (b.home / "document/letter.txt").unlink()
        self.assertIn("1 file ", b("backup"))

    def test_release_counts_from_today(self):
        self.a("offload", "video/project", "--yes")
        env = self.a.env
        self.a("release", "video/project", code=4)
        out = self.a.approved("release", "video/project")
        self.assertIn("2 files", out)
        self.assertIn("without a copy", self.a.windows.read_text())
        tags = json.loads(subprocess.check_output(
            [REAL, "-r", self.repo, "snapshots", "--json"],
            env=env))[0]["tags"]
        self.assertIn(time.strftime("on=%Y-%m-%d"), tags)
        self.a.approved("tidy")
        self.assertIn("released", subprocess.check_output(
            [REAL, "-r", self.repo, "snapshots"], env=env, text=True))


    def test_release_of_a_part_of_a_backup(self):
        self.backup()
        self.a.write("image/1.jpg", "picture")
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        b("pull", "document")
        b("offload", "--remote", "image")
        b("master", "--yes")
        b("backup", "--yes")
        b.approved("release", "image")
        b.approved("tidy")
        kept = subprocess.check_output([REAL, "-r", self.repo, "find",
                                        "1.jpg"], env=b.env, text=True)
        self.assertIn("image/1.jpg", kept)

    def test_release_compares_content(self):
        self.a("offload", "video/project", "--yes")
        self.a("pull", "video/project")
        self.assertNotIn("not on this laptop", " ".join(
            self.a("release", "video/project", "-n").split()))
        self.a.write("video/project/raw.mov", "b" * 5000)
        self.assertIn("1 file ", self.a("release", "video/project", "-n"))

    def test_new_files_in_an_offloaded_folder(self):
        self.a("offload", "video/project", "--yes")
        self.a("pull", "video/project")
        self.backup()
        for i in range(250):
            self.a.write(f"video/project/{i}.txt")
        self.backup()
        shutil.rmtree(self.a.home / "video/project")
        out = self.a("backup", code=5)
        self.assertIn("250 files", out)
        self.assertIn("video/project", out)


class Names(Case):
    def test_not_utf8(self):
        raw = os.fsencode(self.a.home) + b"/video/project/caf\xe9 "
        with open(raw, "wb") as f:
            f.write(b"kept")
        self.backup()
        self.assertNotIn("gone since", self.backup())
        self.a("offload", "video/project", "--yes")
        self.assertFalse(os.path.exists(raw))
        self.a("pull", "video/project")
        with open(raw, "rb") as f:
            self.assertEqual(f.read(), b"kept")

    def test_folder_modes_survive(self):
        self.a.write(".ssh/keys/id", "key")
        for name in (".ssh", ".ssh/keys"):
            (self.a.home / name).chmod(0o700)
        (self.a.home / ".ssh/empty").mkdir(mode=0o750)
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        b("pull", ".ssh/keys/id")
        b("pull", ".ssh")
        for name, mode in ((".ssh", 0o700), (".ssh/keys", 0o700),
                           (".ssh/empty", 0o750)):
            self.assertEqual((b.home / name).stat().st_mode & 0o777, mode)

    def test_remote_part_of_a_local_folder(self):
        self.a("offload", "video/project", "--yes")
        self.a("pull", "video/project/cut")
        self.assertIn("raw.mov", self.a("find", "project", "--remote"))
        self.assertTrue(self.a("find", "project").startswith("partly"))

    def test_own_settings_stay(self):
        self.a("offload", ".config/depot", "--yes", code=1)


class Approval(Case):
    def test_direct_restore_needs_approval(self):
        self.backup()
        self.a.write("document/stray.txt")
        command = ("restic restore latest --target . --delete "
                   "--include /document")
        self.a(*command.split(), code=4)
        self.a("batch", "-n", command)
        self.a("batch", command, code=4)
        self.assertTrue(self.a.has("document/stray.txt"))

    def test_window_text_is_one_line_per_item(self):
        name = "x\nNothing will be deleted."
        self.a.write(f"image/{name}/a.png")
        self.a("offload", f"image/{name}", "--yes")
        self.a.approved("release", f"image/{name}")
        self.assertIn("x\\nNothing", self.windows()[0])
        self.a("batch", "-n", "release " + "x" * 3000, code=1)

    def test_password_covers_the_questions(self):
        self.backup()
        self.a("offload", "video/project", "--yes")
        self.a.approved("batch", "release video/project", "offload document")
        self.assertEqual(len(self.windows()), 1)
        self.assertIn("Clear ~/document", self.windows()[0])
        self.assertFalse(self.a.has("document"))

    def windows(self):
        try:
            return self.a.windows.read_text().splitlines()
        except FileNotFoundError:
            return []

    def test_yes_is_not_enough(self):
        self.backup()
        for args in (["tidy"], ["restic", "forget", "latest"],
                     ["restic", "--", "--verbose", "prune"],
                     ["restic", "cat", "masterkey"],
                     ["restic", "dump", "-qt", "x", "latest", "/a"],
                     ["batch", "--yes", "tidy"]):
            self.assertIn("--headless", self.a(*args, code=4), args)
        self.a("restic", "snapshots")
        self.a.program("unix_chkpwd", "exit 7\n")
        self.assertIn("not approved", self.a.approved("tidy", code=4))
        self.assertEqual(len(self.windows()), 3)
        self.assertIn("not approved", self.a(
            "restic", "forget", "latest", "--headless", code=4))

    def test_batch_asks_once(self):
        self.backup()
        self.a("offload", "video/project", "--yes")
        self.assertIn("preview", self.a(
            "batch", "-n", "pull video/project", "tidy"))
        self.assertFalse(self.a.has("video/project"))
        out = self.a.approved(
            "batch", "--yes", "pull video/project", "release video/project",
            "backup", "tidy", "offload document")
        self.assertIn("== tidy", out)
        self.assertEqual(len(self.windows()), 1)
        for text in ("1. pull video/project", "2 files without a copy",
                     "delete backup history", "5. offload document"):
            self.assertIn(text, self.windows()[0])
        self.assertTrue(self.a.has("video/project/raw.mov"))
        self.assertFalse(self.a.has("document"))

    def test_batch_stops_at_a_failure(self):
        self.backup()
        out = self.a("batch", "--yes", "offload nothing-here", "backup",
                     code=1)
        self.assertIn("nothing was run", out)
        self.assertEqual(self.a("batch", "backup", code=5).count("=="), 1)
        self.during_batch()

    def during_batch(self):
        self.a.write("document/late.txt")
        self.a.program("restic", f"""case " $* " in
    *" --dry-run "*) ;;
    *" backup "*) exit 1 ;;
esac
exec {REAL} "$@"
""")
        out = self.a("batch", "--yes", "backup", "offload document", code=1)
        self.assertIn("not run: offload document", out)
        self.assertTrue(self.a.has("document/late.txt"))
