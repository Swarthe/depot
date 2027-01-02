"""End-to-end tests of the everyday commands."""

import json
import os
import shutil
import subprocess
import sys
import unittest

from tests.common import ODD, Case, Laptop


class Rules(Case):
    def test_what_is_kept_and_skipped(self):
        keep = ["code/app/.env", "code/app/.git/HEAD", "code/app/build/x",
                "code/target/plain.txt", ".config/unity3d/Game/save.dat",
                ".config/service.key", ".config/gnupg/private.key",
                ".ssh/id_ed25519", ".minecraft/saves/w/level.dat",
                ".claude/projects/p/memory/MEMORY.md", ".claude/CLAUDE.md",
                ".local/share/keepass/passwords.kdbx",
                ".local/share/pass/data.pass", ".config/fish/config.fish",
                ".local/share/fish/fish_history",
                ".claude/projects/p/s.jsonl", ".codex/sessions/2027/r.jsonl",
                ".mozilla/firefox/x/cookies.sqlite", "x/deep/f.d",
                "f.txt2", "odd 1/f", "r/keep.raw", "ab/f", "sub/a-b/f"]
        skip = ["code/app/node_modules/m/i.js", "code/app/.venv/bin/python",
                ".cache/big", ".local/share/llama.cpp/m.gguf",
                ".minecraft/assets/a", ".codex/auth.json",
                ".claude/.credentials.json", ".android/avd/disk.img",
                "data/huge.bin", "iso [1]/arch.iso", ".keras/m.h5",
                "code/rust/target/debug/bin",
                "code/trade/data/t.csv",
                ".config/app/GPUCache/data_0", "x/deep/f.a",
                "y/x/1/2/deep/f.c", "f.tat2", "odd [1]/f", "r/other.raw",
                "a-b/sub/f"]
        for path in keep + skip:
            self.a.write(path)
        self.a.write("data/.nobackup", "")
        conf = self.a.home / ".config/depot/config.toml"
        conf.write_text(conf.read_text() + 'names_only = ["iso [1]"]\n')
        self.a.write(".config/depot/exclude.txt", "$HOME/code/trade/data\n"
                     "x/**/deep/*.[a-c]\n*.t[^x]t2\nodd \\[1\\]\n"
                     "*.raw\n!keep.raw\n$HOME/a?b\n")
        self.a.write("code/rust/target/CACHEDIR.TAG",
                     "Signature: 8a477f597d28d172789f06886806bc55")
        says = subprocess.run(
            [sys.executable, "-c",
             "import sys\nfrom depot import config, rules\n"
             "f = rules.reader(config.load())\n"
             "for p in sys.argv[1:]:\n"
             "    parts = p.split('/')\n"
             "    print(any(f('/'.join(parts[:i + 1]))"
             " for i in range(len(parts))))", *keep, *skip],
            env=self.a.env, stdout=subprocess.PIPE, text=True, check=True)
        self.assertEqual(says.stdout.split(),
                         ["False"] * len(keep) + ["True"] * len(skip))
        self.backup()
        remote = self.a.remote()
        self.assertEqual([p for p in keep if p not in remote], [])
        self.assertEqual([p for p in skip if p in remote], [])
        self.assertIn("document/link", remote)
        self.assertIn(f"document/{ODD}", remote)
        big = self.a.write(".cache/huge/blob")
        os.truncate(big, 60 * 10**6)
        out = self.a("status", "--skipped", "--json", "-n")
        found, = json.loads(out)["skipped"]
        self.assertEqual((found["path"], found["first_listed"]),
                         (".cache", True))
        out = self.a("status", "--skipped")
        self.assertIn("60.0 MB  .cache  (not listed before)\n", out)
        self.assertNotIn("document", out)
        self.assertNotIn("new since", out)
        for name in ("archive.tar", "node_modules/blob"):
            os.truncate(self.a.write(f"document/new/{name}"), 70 * 10**6)
        out = self.a("status", "--skipped")
        self.assertNotIn("(not listed before)", out.split(".cache")[1])
        new, skipped = out.split("never backed up")
        self.assertIn("70.0 MB  document/new\n", new)
        self.assertIn("70.0 MB  document/new/node_modules", skipped)


class Deletes(Case):
    def test_delete_reaches_second_laptop(self):
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        b("pull", "--delete", "--yes")
        self.assertEqual((b.home / "document/letter.txt").read_text(), "one")
        self.assertTrue(b.has(f"document/{ODD}"))
        b.write("code/app/node_modules/keep.js")
        b.write("document/stray.txt", "never backed up")
        (self.a.home / "document/letter.txt").unlink()
        self.a.write("document/new.txt")
        self.backup()
        self.assertNotIn("document/letter.txt", self.a.remote())
        self.assertIn("needs confirmation", b("pull", "--delete", code=5))
        self.assertTrue(b.has("document/letter.txt"))
        b("pull", "--delete", "--yes")
        self.assertFalse(b.has("document/letter.txt"))
        self.assertTrue(b.has("document/new.txt"))
        self.assertTrue(b.has("code/app/node_modules/keep.js"))
        trash = list((b.home / ".local/share/depot/trash").rglob("stray*"))
        self.assertEqual(len(trash), 1)

    def test_large_deletion_needs_confirmation(self):
        for i in range(250):
            self.a.write(f"image/{i}.jpg")
        self.backup()
        shutil.rmtree(self.a.home / "image")
        out = self.a("backup", code=5)
        self.assertIn("250 files", out)
        self.assertIn("image/3.jpg", self.a.remote())
        self.a("backup", "--yes")
        self.assertNotIn("image/3.jpg", self.a.remote())

    def test_old_version(self):
        self.backup()
        day = subprocess.check_output(["date", "+%F"], text=True).strip()
        self.a.write("document/letter.txt", "two!")
        self.a("pull", "--at", day, "document/letter.txt")
        old = self.a.home / f"restored/{day}/document/letter.txt"
        self.assertEqual(old.read_text(), "one")
        now = self.a.home / "document/letter.txt"
        self.assertEqual(now.read_text(), "two!")
        now.unlink()
        self.backup()
        # A deleted file, from the first question to the version.
        hint = "depot find --old letter.txt"
        self.assertIn(hint, self.a("find", "letter.txt"))
        self.assertIn(hint, self.a("pull", "document/letter.txt", code=1))
        self.assertIn("earlier day", self.a("pull", "--at", day,
                                            "document/letter.txt", code=1))
        self.a("pull", "document", "--to", "old", code=2)
        self.a("pull", "--delete", "--at", day, code=2)
        self.a("pull", "--at", day + "T12:00", code=1)


class Offload(Case):
    def test_offloaded_for_good_stays_quiet(self):
        self.backup()
        self.a("offload", "video/project", "--yes")
        for _ in range(2):
            out = self.backup()
            self.assertNotIn("gone", out)
            self.assertNotIn("video/project", out)
        self.a("pull")
        self.assertFalse(self.a.has("video/project"))
        self.assertNotIn("lacks", self.a("offload", "video", "--yes"))
        self.backup()
        self.a("pull")
        self.assertFalse(self.a.has("video"))
        self.assertIn("remote", self.a("find", "raw.mov"))

    def test_round_trip(self):
        self.backup()
        self.assertIn("needs confirmation",
                      self.a("offload", "video/project", code=5))
        self.assertTrue(self.a.has("video/project/raw.mov"))
        self.a("offload", "video/project", "--yes")
        self.assertFalse(self.a.has("video/project"))
        # The latest backup still has it, but it is not wanted back here.
        self.assertIn("~/video/project (2 of 2 files only remote)",
                      self.a("status"))
        for args in (["pull"], ["pull", "--delete", "--yes"]):
            self.assertIn("still remote only: ~/video/project\n",
                          self.a(*args))
            self.assertFalse(self.a.has("video/project"))
        self.assertIn("2 files to fetch",
                      self.a("pull", "--with-offloaded", "-n"))
        self.a("pull", "video/project")
        self.assertTrue(self.a.has("video/project/cut/final.mov"))
        self.assertIn("(also here)", self.a("status"))
        self.a("offload", "video/project", "--yes")
        self.backup()
        self.a.approved("tidy")
        self.assertIn("video/project", self.a("status"))
        self.assertIn("remote", self.a("find", "raw.mov"))
        out = self.a("pull", "video")
        self.assertIn("still remote only", out)
        self.assertFalse(self.a.has("video/project"))
        self.a("pull", "video/project/cut")
        self.assertTrue(self.a.has("video/project/cut/final.mov"))
        self.assertFalse(self.a.has("video/project/raw.mov"))
        self.backup()
        self.a("pull", "video/project")
        raw = self.a.home / "video/project/raw.mov"
        self.assertEqual(raw.read_text(), "r" * 5000)

    def test_refuses_skipped_files(self):
        self.a.write("code/app/main.py")
        self.a.write("code/app/data/set.csv", "precious")
        self.a.write("code/app/data/.nobackup", "")
        out = self.a("offload", "code/app", "--yes", code=1)
        self.assertIn("set.csv", out)
        self.assertTrue(self.a.has("code/app/data/set.csv"))
        self.a("offload", "code/app", "--yes", "--everything")
        self.assertFalse(self.a.has("code/app"))
        self.a("pull", "code/app")
        got = self.a.home / "code/app/data/set.csv"
        self.assertEqual(got.read_text(), "precious")

    def test_refuses_dangerous_paths(self):
        self.a("offload", ".", "--yes", code=1)
        self.a("offload", ".config", "--yes", code=1)
        self.a("offload", "/etc", "--yes", code=1)
        self.assertTrue(self.a.has(".config/depot/config.toml"))

    def test_refuses_unreadable(self):
        self.a.write("video/project/locked").chmod(0)
        self.a("offload", "video/project", "--yes", code=1)
        self.assertTrue(self.a.has("video/project/raw.mov"))

    def test_pull_keeps_newer_local_file(self):
        self.a("offload", "video/project", "--yes")
        self.a.write("video/project/raw.mov", "edited since")
        self.a("pull", "video/project")
        raw = self.a.home / "video/project/raw.mov"
        self.assertEqual(raw.read_text(), "edited since")
        self.assertTrue(self.a.has("video/project/cut/final.mov"))

    def test_odd_names_and_release(self):
        self.a.write(f"image/{ODD}/a.png", "png")
        self.a("offload", f"image/{ODD}", "--yes")
        self.assertFalse(self.a.has(f"image/{ODD}"))
        self.a("pull", f"image/{ODD}")
        self.assertTrue(self.a.has(f"image/{ODD}/a.png"))
        self.a.approved("release", f"image/{ODD}")
        self.assertIn("not offloaded",
                      self.a("release", f"image/{ODD}", code=1))


class Master(Case):
    def test_handover_with_partial_copy(self):
        for i in range(250):
            self.a.write(f"image/{i}.jpg")
        self.backup()
        b = Laptop(self.base, "b", self.repo)
        b("pull", "document")
        self.assertIn("not taken it over", b("backup", code=1))
        b("master", "--yes")
        self.assertIn("250 files", b("backup", code=5))
        b("offload", "--remote", "image")
        b("offload", "--remote", "video")
        b("backup")
        self.assertIn("not taken it over", self.a("backup", code=1))
        b.approved("tidy")
        self.assertIn("image/3.jpg", b.remote())
        b("pull", "image")
        self.assertTrue(b.has("image/3.jpg"))


class Agents(Case):
    def test_find_names_a_folder_once(self):
        self.backup()
        out = self.a("find", "project")
        self.assertIn("video/project/", out)
        self.assertNotIn("raw.mov", out)
        self.assertIn("raw.mov", self.a("find", "project", "--all"))
        self.assertIn("raw.mov", self.a("find", "project", "raw"))

    def test_guide_needs_no_settings(self):
        shutil.rmtree(self.a.home / ".config")
        self.assertIn("search names", self.a(code=2))
        self.assertTrue(self.a("guide").startswith("Start with"))
        self.assertIn("LUKS", self.a("guide", "new-laptop"))
        self.assertIn("new-laptop", self.a("guide", "../README", code=1))


class DryRun(Case):
    def state(self):
        skip = ("/.cache/", "/bin/")
        return {str(p): (p.lstat().st_mtime_ns, p.lstat().st_size)
                for p in self.base.rglob("*")
                if not p.is_dir() and not any(x in str(p) for x in skip)
                and "/locks/" not in str(p)}

    def test_nothing_changes(self):
        self.a.write("code/node_modules/x.js")
        self.backup()
        self.a("offload", "video/project", "--yes")
        self.a.write("document/more.txt")
        b = Laptop(self.base, "b", self.repo)
        b("pull", "document")
        b.write("document/stray.txt")
        before = self.state()
        for args in (["init"], ["unlock"], ["lock"], ["backup"],
                     ["offload", "document"], ["offload", "code"],
                     ["offload", "--remote", "document"],
                     ["release", "video/project"], ["pull"],
                     ["pull", "video/project"], ["tidy"], ["master"],
                     ["system", "save"], ["system", "ignore", "/etc/x"]):
            self.assertIn("dry", self.a(*args, "-n").lower(), args)
        self.assertIn("code/node_modules", self.a("offload", "code", "-n"))
        self.assertIn("stray", b("pull", "--delete", "-n"))
        self.assertEqual(self.state(), before)


class Session(Case):
    def test_window(self):
        program = self.a.program
        self.backup()
        env = {"DISPLAY": ":99", "RESTIC_PASSWORD": ""}
        bad = "echo 'error while loading shared libraries' >&2; exit 127\n"
        for name in ("pinentry-qt", "pinentry-gtk", "pinentry-gnome3",
                     "pinentry-qt5", "pinentry-gtk-2"):
            program(name, bad)
        program("zenity", "echo 'test passphrase, not real'\n")
        program("keyctl", "[ $1 = padd ] && cat > /dev/null; echo 1\n")
        self.assertIn("unlocked",
                      self.a("unlock", "--headless", env=env))
        program("pinentry-gtk", "echo 'OK hi'; echo 'D wrong%25'\n")
        self.assertIn("wrong passphrase; nothing",
                      self.a("unlock", "--headless", env=env, code=4))
        out = self.a("pull", "-n", env={"RESTIC_PASSWORD": "wrong"}, code=4)
        self.assertIn("wrong passphrase; run 'depot unlock'", out)
        self.assertNotIn("{", out)
        program("pinentry-gtk", "echo 'ERR 83886179 cancelled'\n")
        self.assertIn("cancelled",
                      self.a("unlock", "--headless", env=env, code=4))
        self.assertIn("--headless", self.a("unlock", env=env, code=4))
        none = env | {"DISPLAY": "", "WAYLAND_DISPLAY": ""}
        self.assertIn("own terminal",
                      self.a("unlock", "--headless", env=none, code=4))

    def test_locked_and_offline(self):
        self.backup()
        shutil.move(self.repo, self.base / "gone")
        self.assertIn("letter", self.a("find", "letter"))
        none = {"RESTIC_PASSWORD": ""}
        self.assertIn("terminal", self.a("unlock", code=4, env=none))
        self.a.program("restic", "exec sleep 30\n")
        code = ("import sys; from depot import cli, restic\n"
                "restic.NOTICE, restic.PATIENCE = 0.2, 1\n"
                "sys.exit(cli.main(sys.argv[1:]))")
        for command in ("pull", "check"):
            out = subprocess.run(
                [sys.executable, "-c", code, command], env=self.a.env,
                capture_output=True, text=True, timeout=20)
            self.assertEqual(out.returncode, 1)
            self.assertRegex(out.stderr,
                             "(?s)no answer yet.*no answer from")

    def test_messages(self):
        code = ("from depot import ui; import sys\n"
                "ui.say('warning: ' + 'long words ' * 12 + '\\n'"
                " + '    depot pull ' + 'x' * 90)\n"
                "assert ui.paint('a', ui.RED, open('/dev/null')) == 'a'")
        cmd = [sys.executable, "-c", code]
        plain = subprocess.check_output(cmd, env=self.a.env, text=True)
        self.assertEqual(len(plain.splitlines()), 2)
        self.assertNotIn("\x1b", plain)

        def shown(**env):
            ours, theirs = os.openpty()
            subprocess.run(cmd, stdout=theirs, check=True,
                           env=self.a.env | {"TERM": "xterm"} | env)
            os.close(theirs)
            text = os.read(ours, 4096).decode()
            os.close(ours)
            return text
        text = shown(COLUMNS="60")
        self.assertIn("\x1b[1;33mwarning:\x1b[0m long", text)
        self.assertGreater(len(text.splitlines()), 3)
        self.assertIn("    depot pull " + "x" * 90, text)
        self.assertNotIn("\x1b", shown(NO_COLOR="1"))

        for answer, code in (("yes", 0), ("no", 1)):
            ours, theirs = os.openpty()
            os.write(ours, answer.encode() + b"\n")
            out = subprocess.run(
                [sys.executable, "-c",
                 "from depot import ui; ui.confirm('Go on?', False)"],
                stdin=theirs, capture_output=True, env=self.a.env)
            self.assertEqual(out.returncode, code)
            os.close(theirs)
            os.close(ours)

    def test_keyring(self):
        code = ("from depot import session as s; s.NAME='depot-test';"
                "s.store('pä ss', 0.01);"
                "assert s.passphrase()=='pä ss'; assert s.lock();"
                "assert not s.unlocked(); assert not s.lock()")
        subprocess.run([sys.executable, "-c", code], check=True,
                       env=self.a.env | {"RESTIC_PASSWORD": ""})


if __name__ == "__main__":
    unittest.main()
