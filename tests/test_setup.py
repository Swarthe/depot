"""Connecting, disconnecting, and systems that lack something."""

import os
import shutil
import unittest

from tests.common import Case, Laptop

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
        self.assertEqual(c("remind"), "")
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
        c("pull", "document")
        self.assertTrue(c.has("document/letter.txt"))
        self.assertIn("disconnect", c("init", "--repository", "/x", code=1))

        self.assertIn("nothing was removed", c("disconnect", "-n"))
        c("disconnect", code=5)
        c("disconnect", "--yes")
        self.assertFalse((self.base / "key").exists())
        self.assertFalse(c.has(".cache/depot"))
        self.assertTrue(c.has("document/letter.txt"))
        self.assertIn("run 'depot init'", c("status", code=1))
        self.assertIn("not connected", c("disconnect", "--yes"))
        c(*args)
        self.assertIn("letter", c("find", "letter"))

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


if __name__ == "__main__":
    unittest.main()
