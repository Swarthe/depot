"""Fake homes and a local restic repository for end-to-end tests."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "src"
ODD = "odd [1] *? $x ' \\ é, a=b.txt"


class Laptop:
    def __init__(self, base, name, repo):
        self.home = base / name
        self.home.mkdir()
        conf = self.home / ".config/depot"
        conf.mkdir(parents=True)
        (conf / "config.toml").write_text(
            f'repository = "{repo}"\nseed = ["document"]\n'
            f'machine = "{name}"\n')
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("XDG_", "RESTIC_", "AWS_"))}
        self.env |= {"HOME": str(self.home), "PYTHONPATH": str(ROOT),
                     "RESTIC_PASSWORD": "test passphrase, not real",
                     "PYTHONDONTWRITEBYTECODE": "1"}
        # Only the System test queries the real package database.
        fake = base / "bin"
        fake.mkdir(exist_ok=True)
        self.fake = fake
        self.program("pacman", "")
        # Stands in for the user, who types the login password in a window.
        self.windows = base / "windows"
        self.program("pinentry-qt",
                     "line=$(grep ^SETDESC)\n"
                     # The real one breaks on long lines.
                     "[ $(printf %s \"$line\" | wc -c) -lt 990 ] || exit 2\n"
                     f"printf '%s\\n' \"$line\" >> {self.windows}\n"
                     "echo OK; echo D login word\n")
        self.program("unix_chkpwd",
                     "[ \"$(tr -d '\\0')\" = 'login word' ]\n")
        self.env["DISPLAY"] = ":99"
        self.env["PATH"] = f"{fake}:{self.env['PATH']}"

    def __call__(self, *args, code=0, env=None):
        out = subprocess.run(
            [sys.executable, "-m", "depot", *args], cwd=self.home,
            env=self.env | (env or {}), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if out.returncode != code:
            raise AssertionError(
                f"{args}: exit {out.returncode}, not {code}\n{out.stdout}")
        return out.stdout

    def program(self, name, body):
        path = self.fake / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    def approved(self, *args, **kwargs):
        """Run a command that opens the approval window."""
        return self(args[0], "--headless", *args[1:], **kwargs)

    def write(self, rel, text="x"):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def has(self, rel):
        return os.path.lexists(self.home / rel)

    def remote(self):
        self("refresh")
        out = self("find", "", "--all", "--json", "--limit", "100000")
        return {r["path"] for r in json.loads(out)}


class Case(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="depot-test-"))
        self.addCleanup(shutil.rmtree, self.base)
        self.repo = self.base / "repo"
        self.a = Laptop(self.base, "a", self.repo)
        subprocess.run(["restic", "init", "-q", "-r", self.repo],
                       env=self.a.env, check=True)
        self.a.write("document/letter.txt", "one")
        self.a.write(f"document/{ODD}", "odd")
        self.a.write("video/project/raw.mov", "r" * 5000)
        self.a.write("video/project/cut/final.mov", "f" * 3000)
        self.a.write("video/clip.mp4", "c")
        (self.a.home / "document/link").symlink_to("letter.txt")

    def backup(self, laptop=None):
        return (laptop or self.a)("backup")
