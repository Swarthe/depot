"""Recording and applying system changes, with stand-ins for sudo."""

import json
import os
import shutil
import sys
import tarfile

from tests.common import ROOT, Case

sys.path.insert(0, str(ROOT))


class System(Case):
    def test_capture(self):
        real = {"PATH": os.environ["PATH"]}
        conf = self.a.home / ".config/depot/config.toml"
        conf.write_text(conf.read_text() + 'names_only = ["~/iso"]\n')
        self.a.write("iso/arch.iso", "123")
        self.a.write(".local/share/llama.cpp/m.gguf", "1")
        self.a("system", "save", env=real)
        dest = self.a.home / ".local/share/depot/system/a"
        etc = dest / "common/etc"
        self.assertEqual((dest / "names-only.txt").read_text(),
                         "1\t.local/share/llama.cpp/m.gguf\n3\tiso/arch.iso\n")
        self.assertTrue((etc / "locale.conf").exists())
        self.assertFalse((etc / "passwd").exists())
        self.assertFalse((etc / "fstab").exists())
        self.assertTrue((dest / "machine/etc/fstab").exists())
        packages = (dest / "packages.txt").read_text().split()
        self.assertGreater(len(packages), 50)
        self.assertNotIn("nvidia-utils", packages)
        self.assertIn("shell ", (dest / "user.txt").read_text())
        self.assertFalse((dest / "common/usr/share/mime").exists())
        self.assertNotIn("needs you", self.a("system", "diff", env=real))
        (etc / "locale.conf").write_text("LANG=other\n")
        self.assertIn("/etc/locale.conf",
                      self.a("system", "diff", env=real))


    def test_root_files_and_second_machine(self):
        fake = self.base / "root"
        fake.mkdir()
        sudo = fake / "sudo"
        sudo.write_text("#!/bin/sh\n[ \"$2\" != tar ] || "
                        "exec tar -C / -cf - etc/hostname\n")
        sudo.chmod(0o755)
        real = {"PATH": f"{fake}:{os.environ['PATH']}"}
        real["PATH"] = f"{self.a.fake}:{real['PATH']}"
        (self.a.fake / "pacman").unlink()

        def windows():
            return len(self.a.windows.read_text().splitlines())
        dry = self.a("backup", "-n", env=real)
        self.assertIn("would ask for your login password", dry)
        self.assertIn("not saved", self.a("backup", env=real))
        self.a.approved("backup", env=real)
        self.assertEqual(windows(), 1)
        self.assertNotIn("not saved", self.a("backup", env=real))
        state = self.a.home / ".local/state/depot/state.json"
        state.write_text("{}")
        self.a.approved("batch", "backup", "tidy", env=real)
        self.assertEqual(windows(), 2)              # one for both
        base = self.a.home / ".local/share/depot/system"
        self.assertTrue((base / "a/root").is_dir())
        self.assertEqual((base / "a/root").stat().st_mode & 0o77, 0)
        (base / "a/root/marker").write_text("kept")
        conf = self.a.home / ".config/depot/config.toml"
        self.assertTrue((base / "a/root/etc/hostname").exists())
        sudo.write_text("#!/bin/sh\nexit 1\n")
        known = json.loads(state.read_text())
        known["root_files"]["/etc/sudoers"] = [1, 1]    # changed since
        state.write_text(json.dumps(known))
        self.assertIn("copy is kept", self.a.approved("backup", env=real))
        self.assertEqual(windows(), 3)
        self.a.program("unix_chkpwd", "exit 7\n")
        self.assertIn("asks again", self.a.approved("backup", env=real))
        self.assertTrue((base / "a/root/marker").exists())
        conf.write_text(conf.read_text().replace('"a"', '"b"'))
        self.a("system", "save", env=real)
        self.assertEqual({p.name for p in base.iterdir()}, {"a", "b"})
        out = self.a("system", "diff", env=real)
        self.assertIn("record of a", out)
        found = out.split("needs you:")[1]
        self.assertEqual(found.count("\n    "), 1, out)    # only root/
        self.assertIn("root-only files", found)
        self.assertIn("nothing", out)

    def test_failure_keeps_previous_record(self):
        dest = self.a.home / ".local/share/depot/system/a"
        self.a.write(".local/share/depot/system/a/packages.txt", "old")
        self.assertIn("previous record is kept",
                      self.a("system", "save", code=1))
        self.assertIn("previous record is kept", self.backup())
        self.assertEqual((dest / "packages.txt").read_text(), "old")
        self.assertEqual(len(list(dest.parent.iterdir())), 1)

    def test_scan_finds_altered_files(self):
        from depot import packages
        good, bad = self.base / "good", self.base / "bad"
        for p in (good, bad):
            p.write_text("abc")
            os.utime(p, (5, 5))
        digest = packages._hash(good)
        attrs = {b"type": b"file", b"size": b"3", b"time": b"9.0",
                 b"sha256digest": digest}
        self.assertFalse(packages.altered(str(good), attrs))
        bad.write_text("abX")
        self.assertTrue(packages.altered(str(bad), attrs))
        link = {b"type": b"link", b"link": b"a\\040b"}
        (self.base / "l").symlink_to("a b")
        self.assertFalse(packages.altered(str(self.base / "l"), link))

    def other_laptop(self):
        """A record of laptop 'old', and stand-ins for pacman and sudo."""
        fake = self.base / "bin"
        log = self.base / "log"
        (fake / "pacman").write_text(f"""#!/bin/sh
case "$1" in
    -Qqen) echo foo; echo newhere ;;
    -Qqem) ;;
    -Qq) echo foo; [ -e {log} ] && echo bar ;;
    -Slq) echo foo; echo bar ;;
esac
""")
        (fake / "sudo").write_text(f"""#!/bin/sh
[ "$1" != -A ] || shift
echo "$*" >> {log}
[ "$1" != tar ] || cat > {self.base}/$(grep -c ^tar {log}).tar
""")
        (fake / "pacman-conf").write_text("#!/bin/sh\necho core\n")
        (fake / "pacman-conf").chmod(0o755)
        opt = self.base / "opt"
        (opt / "2").mkdir(parents=True)
        conf = self.a.home / ".config/depot/config.toml"
        conf.write_text(conf.read_text() + f'extra = ["{opt}/*/users"]\n')
        for game in "123":
            self.a.write(f".local/share/depot/extra/old{opt}/{game}"
                         "/users/save", "recorded")
        (opt / "3/users").mkdir(parents=True)
        (opt / "3/users/save").write_text("new game")
        (fake / "sudo").chmod(0o755)
        rec = ".local/share/depot/system/old"
        for name, text in {
                "packages.txt": "foo\nbar\nvanished\nsteam\nodd\n",
                "repos.txt": "steam multilib\nodd g14\n",
                "packages-machine.txt": "nvidia-utils\n",
                "aur.txt": "",
                "user.txt": "name nobody2\nhostname old-box\n"
                            "shell /bin/sh\ngroups root nosuchgroup\n",
                "common/etc/depot-new.conf": "x = 1\n",
                "common/usr/local/bin/depot-hook": "#!/bin/sh\n",
                "common/etc/depot-host": "127.0.0.1 old-box\n",
                "common/etc/depot-owned": "from bar",
                "common/etc/depot-orphan": "from gone",
                "owners.txt": "/etc/depot-owned\tbar\n"
                              "/etc/depot-orphan\tgone\n",
                "common/etc/depot-other": "old-boxes are fine\n",
                "common/usr/bin/depot-tool": "binary",
                "review/etc/pam.d/depot-test": "auth",
                "common/etc/pacman.conf": "recorded under older rules",
                "machine/etc/modprobe.d/depot.conf": "gpu"}.items():
            self.a.write(f"{rec}/{name}", text)
        etc = self.a.home / rec / "common/etc"
        (etc / "depot-good").symlink_to("/etc/depot-new.conf")
        (etc / "depot-bad").symlink_to("/usr/lib/nowhere.service")
        return log, opt

    def test_plan(self):
        log, opt = self.other_laptop()
        out = self.a("system", "diff")
        auto, manual = out.split("needs you:")
        for text in ("packages: bar steam", "[multilib]",
                     f"restore {opt}/2/users", "add     /etc/depot-new.conf",
                     "/etc/depot-other", "/etc/depot-good", "/bin/sh",
                     "root"):
            self.assertIn(text, auto)
        for text in ("write /etc/depot-bad", "join group nosuchgroup",
                     "write /etc/depot-owned (needs package bar)",
                     "write /etc/depot-orphan (needs package gone)"):
            self.assertIn(text, auto)
        for text in ("vanished", "old-box", "/usr/bin/depot-tool",
                     "/etc/pam.d/depot-test", "/etc/pacman.conf",
                     "[g14]",
                     f"{opt}/3/users", f"game saves: {opt}/1/users",
                     "only here: newhere"):
            self.assertIn(text, manual)
        self.assertNotIn("modprobe", out)
        self.assertNotIn("nvidia", out)
        self.assertIn("hardware-specific", out)
        self.a("system", "ignore", "/usr/bin/depot-*")
        self.assertNotIn("depot-tool", self.a("system", "diff"))
        self.assertIn("--headless",
                      self.a("system", "apply", "--yes", code=4))
        self.assertFalse(log.exists())

    def test_plan_choices(self):
        log, opt = self.other_laptop()
        self.assertIn("dry run", self.a("system", "apply", "-n"))
        self.assertIn("nothing to do for /etc/typo:",
                      self.a("system", "apply", "/etc/typo", "-n"))
        plan = json.loads(self.a("system", "diff", "--json").strip())
        self.assertEqual(plan["repos"], ["multilib"])
        named = self.a("system", "diff", "/etc/pam.d/*", "groups")
        self.assertIn("add     /etc/pam.d/depot-test", named)
        self.assertNotIn("packages", named)
        self.assertFalse(log.exists())

    def test_apply_in_order(self):
        log, opt = self.other_laptop()
        self.a.approved("system", "apply")
        self.assertEqual(self.a.windows.read_text().count("SETDESC"), 1)
        calls = log.read_text()
        steps = [calls.index(x) for x in (
            "-S -p  -v",
            "tar ", "pacman -Sy\n", "pacman -S --needed --noconfirm bar",
            "usermod -s")]
        self.assertEqual(steps, sorted(steps))
        self.assertNotIn("-Syu", calls)
        self.assertIn("usermod -s /bin/sh", calls)
        with tarfile.open(self.base / "1.tar") as tar:
            conf = tar.extractfile("etc/pacman.conf").read().decode()
            self.assertIn("\n[multilib]\nInclude", conf)
        with tarfile.open(self.base / "2.tar") as tar:
            self.assertEqual(tar.getnames(), ["usr/local/bin/depot-hook"])
        self.assertEqual((opt / "2/users/save").read_text(), "recorded")
        self.assertEqual((opt / "3/users/save").read_text(), "new game")
        with tarfile.open(self.base / "3.tar") as tar:
            # The hook again, since the stand-in for sudo wrote nothing.
            self.assertEqual(sorted(tar.getnames()),
                             ["etc/depot-good", "etc/depot-new.conf",
                              "etc/depot-other", "etc/depot-owned",
                              "usr/local/bin/depot-hook"])
            self.assertEqual({m.uid for m in tar}, {0})

    def test_apply_named_save(self):
        _, opt = self.other_laptop()
        self.a.approved("system", "apply", f"{opt}/3/users")
        self.assertEqual((opt / "3/users/save").read_text(), "recorded")
        kept = self.a.home / ".local/share/depot/replaced"
        self.assertEqual([p.read_text() for p in kept.rglob("save")],
                         ["new game"])
        self.assertFalse((opt / "2/users").exists())

    def test_risky_files_come_first(self):
        self.other_laptop()
        for i in range(80):
            self.a.write(".local/share/depot/system/old/common/etc/"
                         f"depot-{i:03}-with-a-long-name.conf", "x")
        self.a.approved("system", "apply", "/etc/*")
        window = self.a.windows.read_text()
        self.assertLess(len(window), 1000)
        self.assertLess(window.index("/etc/pam.d/depot-test"),
                        window.index("Needs your approval"))
        self.assertIn("more lines", window)
        full = self.a.home / ".local/state/depot/approval.txt"
        self.assertIn("depot-079-", full.read_text())

    def test_failed_package(self):
        log, _ = self.other_laptop()
        sudo = self.a.fake / "sudo"
        sudo.write_text(sudo.read_text()
                        + 'case "$*" in "pacman -S "*bar*) exit 1 ;; esac\n')
        self.a.program("pacman", """case "$1" in
    -Qqen|-Qq) echo foo ;;
    -Slq) echo foo; echo bar ;;
esac
""")
        out = self.a.approved("system", "apply")
        self.assertIn("needs package bar", out.split("left over")[1])
        self.assertIn("warning: bar was not installed", out)
        self.assertIn("pacman -S --needed --noconfirm steam", log.read_text())
        self.assertIn("usermod -s /bin/sh", log.read_text())
        with tarfile.open(self.base / "3.tar") as tar:
            self.assertNotIn("etc/depot-owned", tar.getnames())

    def test_extra_folders(self):
        steam = self.base / "steam"
        save = steam / "1/users/save.dat"
        save.parent.mkdir(parents=True)
        save.write_text("level 1")
        conf = self.a.home / ".config/depot/config.toml"
        conf.write_text(conf.read_text() + f'extra = ["{steam}/*/users"]\n')
        self.backup()
        copy = f".local/share/depot/extra/a{save}"
        self.assertIn(copy, self.a.remote())
        save.unlink()
        (save.parent / "new.dat").write_text("level 2")
        self.backup()
        self.assertFalse(self.a.has(copy))
        (save.parent / "new.dat").chmod(0)
        (save.parent / "new.dat").touch()
        self.assertIn("earlier copy is kept", self.backup())
        shutil.rmtree(steam)
        self.backup()
        self.assertTrue(self.a.has(copy.replace("save", "new")))

    def test_key_warning(self):
        conf = self.a.home / ".config/depot/config.toml"
        text = conf.read_text()
        conf.write_text(text + 'key_expires = "2000-01-01"\n')
        self.assertIn("has expired", self.a("status"))
        conf.write_text(text + 'key_expires = "soon"\n')
        self.assertIn("is not a date", self.a("status"))
        self.assertIn("is not a date", self.a("due"))
        conf.write_text(text + 'key_expires = "2999-01-01"\n')
        self.assertNotIn("expire", self.a("status"))
