"""The passphrase where only root can read it, with a stand-in for sudo."""

import json
import unittest

from tests.common import ROOT, Case
from tests.test_setup import KEYCTL

PASSPHRASE = "test passphrase, not real"


class Vault(Case):
    def setUp(self):
        super().setUp()
        self.key, self.log = self.base / "key", self.base / "sudo"
        self.a.program("keyctl", KEYCTL.format(self.key))
        self.a.program("sudo", f"""echo "$1 $2" >> {self.log}
case "$1" in -S|-n|-k) exit 0 ;; -A) shift ;; esac
exec "$@"
""")
        # Away from the real folder, which may hold the user's own.
        site, folder = self.base / "site", self.base / "root"
        site.mkdir()
        (site / "sitecustomize.py").write_text(
            "import pathlib\nfrom depot import vault\n"
            f"vault.FOLDER = pathlib.Path({str(folder)!r})\n"
            "vault.FILE = vault.FOLDER / 'passphrase'\n")
        self.a.env["PYTHONPATH"] = f"{site}:{ROOT}"
        self.a.env["RESTIC_PASSWORD"] = ""
        self.conf = self.a.home / ".config/depot"
        path = self.conf / "config.toml"
        self.plain = path.read_text()
        path.write_text(self.plain + "sudo = true\nunlock_hours = 1\n")
        self.saved = self.conf / "passphrase"
        self.sealed = folder / "passphrase"

    def types(self, *words):
        """One word per window; the last one from then on."""
        queue = self.base / "queue"
        queue.write_text("".join(f"{w}\n" for w in words))
        self.a.program("pinentry-qt", f"""echo x >> {self.a.windows}
echo OK; echo "D $(head -n 1 {queue})"
[ $(wc -l < {queue}) = 1 ] || sed -i 1d {queue}
""")

    def asked(self):
        count = (len(self.a.windows.read_text().splitlines())
                 if self.a.windows.exists() else 0)
        self.a.windows.unlink(missing_ok=True)
        return count

    def test_move_and_open(self):
        self.saved.write_text(PASSPHRASE)
        warnings = json.loads(self.a("status", "--json"))["warnings"]
        self.assertTrue(any("depot unlock" in x for x in warnings))
        self.types("login word")
        self.assertIn("only root", self.a("unlock", "--headless"))
        self.assertEqual(self.asked(), 1)       # the passphrase was there
        self.assertFalse(self.saved.exists())
        self.assertTrue(self.log.read_text().endswith("-k \n"))
        self.assertEqual(self.sealed.stat().st_mode & 0o777, 0o600)
        self.a("backup")
        self.a("lock")
        self.assertIn("--headless", self.a("backup", code=4))
        self.a("backup", "--headless")
        self.assertEqual(self.asked(), 1)
        self.a("pull", "-n")                    # still open
        self.a("lock")
        self.a("find", "letter")
        self.assertEqual(self.asked(), 0)

    def test_passphrase_changed(self):
        self.types("login word")
        self.sealed.parent.mkdir()
        self.sealed.write_text("an old one")
        self.assertIn("depot unlock",
                      self.a("pull", "-n", "--headless", code=4))
        self.a("lock")
        self.types("login word", PASSPHRASE, "login word")
        self.assertIn("has changed", self.a("unlock", "--headless"))
        self.assertEqual(self.sealed.read_text(), PASSPHRASE)

    def test_wrong_login_password(self):
        self.types(PASSPHRASE, "login word")
        self.a("unlock", "--headless")
        self.a("lock")
        self.types("guess")
        self.assertIn("not approved",
                      self.a("pull", "-n", "--headless", code=4))

    def test_every_time_and_back(self):
        config = self.conf / "config.toml"
        config.write_text(self.plain + "sudo = true\n")
        self.types(PASSPHRASE, "login word")
        self.a("unlock", "--headless")
        self.asked()
        self.a("restic", "snapshots", "--headless")
        self.a("restic", "snapshots", "--headless")
        self.assertEqual(self.asked(), 2)
        self.assertFalse(self.key.exists())
        config.write_text(self.plain)
        self.types(PASSPHRASE)
        self.a("unlock", "--headless")
        self.assertTrue(self.saved.exists())
        self.assertIn("no backup yet", self.a("pull", "-n", code=1))

    def test_init_goes_on_without_it(self):
        self.a("disconnect", "--yes")
        self.types(PASSPHRASE, "guess")
        out = self.a("init", "--headless", "--repository", str(self.repo))
        self.assertIn("was not stored", out)
        self.assertIn("connected", out)
        self.assertFalse(self.saved.exists())
        self.types(PASSPHRASE, "login word")
        self.a("unlock", "--headless")
        self.assertTrue(self.sealed.exists())

    def test_disconnect(self):
        self.types(PASSPHRASE, "login word")
        self.a("unlock", "--headless")
        self.a("disconnect", "--yes", "--headless")
        self.assertFalse(self.sealed.exists() or self.key.exists())


if __name__ == "__main__":
    unittest.main()
