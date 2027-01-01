"""Connecting, disconnecting, and systems that lack something."""

import json
import os
import shutil
import subprocess
import unittest

from tests.common import ROOT, Case, Laptop

# Keeps the test away from the user's own keyring.
KEYCTL = """key={0}
case "$1" in
    search) [ -e $key ] && echo 7 ;;
    padd) cat > $key; echo 7 ;;
    pipe) cat $key ;;
    revoke) rm -f $key ;;
esac
"""


class Init(Case):
    def setUp(self):
        super().setUp()
        self.a.program("keyctl", KEYCTL.format(self.base / "key"))
        self.a.write(".config/depot/exclude.txt", "$HOME/private\n")
        self.a.write("private/x")
        self.backup()

    def fresh(self, name):
        """A device that depot has never run on, without a passphrase."""
        new = Laptop(self.base, name, self.repo)
        shutil.rmtree(new.home / ".config")
        new.env["RESTIC_PASSWORD"] = ""
        return new

    def types(self, word):
        self.a.program("pinentry-qt", f"echo OK; echo 'D {word}'\n")

    def test_new_backup(self):
        c, address = self.fresh("c"), str(self.base / "other")
        self.assertIn("--repository", c("init", code=1))
        self.assertIn("run 'depot init'", c("backup", code=1))
        self.assertEqual(c("due"), "")
        out = c("init", "--repository", address, code=5)
        self.assertIn("--new", out)
        self.assertFalse(c.has(".config/depot"))
        self.assertIn("dry run", c("init", "--repository", address, "--new",
                                   "-n"))
        self.assertFalse(os.path.exists(address))
        out = c("init", "--repository", address, "--new", "--headless")
        self.assertIn("next: depot backup", out)
        c.write("document/a")
        c("backup")
        self.assertIn("document/a", c.remote())
        self.assertIn("leave out --new", c("init", "--new", code=1))

    def test_existing_backup(self):
        c = self.fresh("c")
        args = ("init", "--headless", "--repository", str(self.repo))
        self.assertIn("wrong passphrase", c(*args, code=4))
        self.assertFalse(c.has(".config/depot/config.toml"))
        self.types("test passphrase, not real")
        out = c(*args)
        self.assertIn("from 'a'", out)
        conf = (c.home / ".config/depot/config.toml").read_text()
        self.assertIn('seed = ["document"]', conf)
        self.assertNotIn("machine =", conf)
        self.assertTrue(c.has(".config/depot/exclude.txt"))
        self.assertIn("connected", c("init"))       # still unlocked
        saved = c.home / ".config/depot/passphrase"
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertFalse((self.base / "key").exists())
        c("pull", "document")
        self.assertTrue(c.has("document/letter.txt"))
        self.assertIn("disconnect", c("init", "--repository", "/x", code=1))

        self.assertIn("nothing was removed", c("disconnect", "-n"))
        c("disconnect", code=5)
        c("disconnect", "--yes")
        self.assertFalse(saved.exists())
        self.assertFalse(c.has(".cache/depot"))
        self.assertTrue(c.has("document/letter.txt"))
        self.assertIn("run 'depot init'", c("status", code=1))
        self.assertIn("not connected", c("disconnect", "--yes"))
        c(*args)
        self.assertIn("letter", c("find", "letter"))

    def test_lock(self):
        c = self.fresh("c")
        self.types("test passphrase, not real")
        c("init", "--headless", "--repository", str(self.repo))
        saved = c.home / ".config/depot/passphrase"
        c("master", "--yes")
        c("backup", "--yes")
        self.assertNotIn(".config/depot/passphrase", c.remote())
        c("pull", "--delete", "--yes")
        self.assertTrue(saved.exists())
        self.assertIn("4 hours", c("unlock", "--headless", "--hours", "4"))
        self.assertFalse(saved.exists())        # in memory only from now on
        self.assertTrue((self.base / "key").exists())
        c("pull", "-n")
        self.assertIn("locked", c("lock"))
        self.assertIn("depot unlock", c("pull", "-n", code=4))
        self.assertIn("saved in", c("unlock", "--headless"))
        saved.write_text("an old one")
        self.assertIn("wrong passphrase; run", c("pull", "-n", code=4))

    def test_saved_files(self):
        c, kit = self.fresh("c"), self.base / "kit"
        shutil.copytree(self.a.home / ".config/depot", kit)
        (kit / "credentials").write_text("SOME_KEY=1\n")
        self.types("test passphrase, not real")
        c("init", "--headless", "--from", str(kit))
        saved = c.home / ".config/depot/credentials"
        self.assertEqual(saved.read_text(), "SOME_KEY=1\n")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)

    def test_bare_system(self):
        """No restic, no Arch: installs the one, does without the other."""
        c, bare = self.fresh("c"), self.base / "bare"
        bare.mkdir()
        for path in (self.a.fake, "/usr/bin"):  # stand-ins first
            for name in os.listdir(path):
                if name not in ("restic", "pacman", "keyctl", "sudo",
                                "systemctl") and not (bare / name).exists():
                    os.symlink(f"{path}/{name}", bare / name)
        sudo = bare / "sudo"
        sudo.write_text(f"""#!/bin/sh
case "$*" in *"apt-get install -y restic keyutils"*)
    ln -s /usr/bin/restic {bare}/restic
esac
""")
        sudo.chmod(0o755)
        shutil.copy(sudo, bare / "apt-get")
        c.env["PATH"] = str(bare)
        c.write(".config/depot/config.toml", "unlock_hours = 4\n")
        args = ("init", "--headless", "--repository", str(self.repo))
        # keyutils does not arrive, but that is no reason to give up.
        self.assertIn("--no-install", c(*args, code=1))
        self.assertIn("install restic and keyutils",
                      self.a.windows.read_text())
        self.types("test passphrase, not real")
        out = c(*args, "--no-install")
        self.assertIn("that needs Arch Linux", out)
        self.assertIn("connected", out)
        c("pull", "--headless", "document")
        self.assertTrue(c.has("document/letter.txt"))
        self.assertIn("--headless", c("pull", "document", code=4))
        self.assertIn("Arch Linux only", c("system", "apply", code=1))
        self.assertIn("cannot be kept", c("unlock"))
        c("master", "--headless", "--yes")
        self.assertIn("not recorded",
                      c("backup", "--headless", "--yes"))


    def test_settings_of_another_laptop(self):
        c, kit = self.fresh("c"), self.base / "kit"
        shutil.copytree(self.a.home / ".config/depot", kit)
        self.types("test passphrase, not real")
        args = ("init", "--headless", "--from", str(kit))
        c(*args)
        path = c.home / ".config/depot/config.toml"
        self.assertNotIn("machine", path.read_text())
        path.write_text(path.read_text() + 'machine = "mine"\n')
        self.assertIn("config.toml.old", c(*args))
        self.assertIn('machine = "mine"', path.read_text())
        path.write_text("repository = \n")
        self.assertIn("not valid", c("status", code=1))

    def test_dry_run_asks_for_nothing(self):
        c = self.fresh("c")
        out = c("init", "-n", "--repository", "s3:https://example.org/b/x")
        self.assertIn("would ask for the storage key", out)

    def test_keyring_not_allowed(self):
        c = self.fresh("c")
        c.program("keyctl", "echo Operation not permitted >&2; exit 1\n")
        self.types("test passphrase, not real")
        self.assertIn("connected", c("init", "--headless", "--repository",
                                     str(self.repo)))
        c("pull", "--headless", "document")

    def test_backup_inside_home(self):
        c = self.fresh("c")
        repo = c.home / "bk"
        out = c("init", "--headless", "--new", "--repository", str(repo))
        self.assertIn("inside your home", out)
        c.write("document/a")
        c("backup")
        self.assertFalse([p for p in c.remote() if p.startswith("bk/")])


class Install(Case):
    def install(self, folder, *args, code=0):
        out = subprocess.run(["sh", folder / "install.sh", *args],
                             env=self.a.env, capture_output=True, text=True)
        self.assertEqual(out.returncode, code, out.stderr)
        return out.stdout

    def test_the_clone_can_go(self):
        self.a.program("systemctl", "")
        (self.a.home / ".claude").mkdir()
        clone, app = self.base / "clone", self.a.home / ".local/lib/depot"
        shutil.copytree(ROOT.parent, clone, ignore=shutil.ignore_patterns(
            ".*", "__pycache__", "tests"))
        command = self.a.home / ".local/bin/depot"

        def guide():
            return subprocess.check_output([command, "guide"],
                                           env=self.a.env, text=True)
        self.a.write(".local/lib/depot/other")
        self.install(clone, code=1)
        self.assertTrue((app / "other").exists())
        shutil.rmtree(app)
        settings = self.a.home / ".config/depot/config.toml"
        settings.rename(settings.with_suffix(".away"))
        self.assertIn("depot init", self.install(clone))
        settings.with_suffix(".away").rename(settings)
        self.assertIn("depot status", self.install(clone))
        (app / "src/depot/gone.py").touch()
        self.install(clone)                     # an update
        self.assertFalse((app / "src/depot/gone.py").exists())
        self.install(clone, "--link")
        self.assertEqual(command.resolve(), (clone / "bin/depot").resolve())
        self.install(clone)
        shutil.rmtree(clone)
        self.assertIn("depot status", guide())
        self.assertTrue(self.a.has(".claude/skills/depot/SKILL.md"))
        self.backup()
        self.assertFalse([p for p in self.a.remote()
                          if p.startswith((".local/lib/depot",
                                           ".local/bin/depot",
                                           ".claude/skills/depot"))])

    def test_due(self):
        config = self.a.home / ".config/depot/config.toml"
        state = self.a.home / ".local/state/depot/state.json"
        text = config.read_text()
        self.assertEqual(self.a("due"), "no backup\n")
        self.backup()
        self.assertEqual(self.a("due"), "")
        known = json.loads(state.read_text())
        known["last_backup"] -= 9 * 86400
        state.write_text(json.dumps(known))
        self.assertEqual(self.a("due"), "9 days\n")
        config.write_text(text + 'key_expires = "2020-01-01"\n')
        self.assertEqual(self.a("due"), "9 days, storage key has expired\n")
        config.write_text(text + "remind_days = 0\n")
        self.assertEqual(self.a("due"), "")


if __name__ == "__main__":
    unittest.main()
