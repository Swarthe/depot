"""What a person and a program see of restic's progress."""

import os
import pty
import signal
import subprocess
import sys
import time
import unittest

from tests.common import Case

FOLLOW = """import sys; from depot import progress
print(progress.follow(sys.stdin.buffer, 'a very long folder name'))
"""
LINES = b"""not json
{"message_type":"error","error":{"message":"x: permission denied"}}
{"message_type":"status","percent_done":0.5,"total_bytes":4000,\
"bytes_done":2000}
{"message_type":"summary","data_added":0,"total_bytes_processed":4000}
{"message_type":"exit_error","code":3,"message":"some failed"}
"""


class Progress(Case):
    def follow(self, out):
        subprocess.run([sys.executable, "-c", FOLLOW], input=LINES,
                       env=self.a.env | {"TERM": "xterm"}, stdout=out,
                       check=True)

    def test_for_programs(self):
        with open(self.base / "out", "w+") as f:
            self.follow(f)
            f.seek(0)
            text = f.read()
        self.assertNotIn("\x1b", text)
        self.assertIn("not json\nwarning: x: permission denied\n", text)
        self.assertIn("name: 50%  2.0 kB of 4.0 kB\n", text)
        self.assertIn("name: 4.0 kB, 0 B uploaded in 0 s\n", text)
        self.assertIn("'some failed'", text)

    def test_on_a_terminal(self):
        ours, theirs = pty.openpty()
        os.set_blocking(ours, False)
        subprocess.run(["stty", "cols", "80"], stdin=theirs, check=True)
        self.follow(theirs)
        text = os.read(ours, 9999).decode()
        self.assertIn("━━━━━━━━━━", text)
        self.assertIn("a very long folder …", text)
        self.assertIn("✓", text)
        line = next(x for x in text.split("\r") if "●" in x)
        for code in ("\x1b[2K", "\x1b[36m", "\x1b[2m", "\x1b[0m"):
            line = line.replace(code, "")
        self.assertLess(len(line), 80)

    def test_interrupted(self):
        path = self.a.home / ".config/depot/config.toml"
        plain = path.read_text()
        path.write_text(plain + "limit_upload = 100\n")
        self.a.write("document/big").write_bytes(os.urandom(5 * 10**6))
        for group in (True, False):     # Ctrl+C, or a signal to depot alone
            job = subprocess.Popen(
                [sys.executable, "-m", "depot", "backup"], env=self.a.env,
                cwd=self.a.home, start_new_session=True, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                preexec_fn=lambda: signal.signal(signal.SIGINT,
                                                 signal.default_int_handler))
            for _ in range(200):
                if any((self.repo / "locks").iterdir()):
                    break
                time.sleep(0.05)
            time.sleep(1)
            if group:
                os.killpg(job.pid, signal.SIGINT)
            else:
                job.send_signal(signal.SIGINT)
            out = job.communicate(timeout=30)[0]
            self.assertEqual(job.returncode, 130, out)
            self.assertIn("interrupted; repeat it", out)
        path.write_text(plain)
        self.backup()       # whatever lock was left

    def test_unreadable_file(self):
        self.a.write("document/secret").chmod(0)
        out = self.a("backup", code=3)
        self.assertIn("document/secret", out)
        self.assertIn("could not be read and are not in this backup", out)
        self.assertIn("home folder: ", out)
        self.assertIn("next one is due in 7 days", out)
        self.assertIn("left out files", self.a("status"))
        (self.a.home / "document/secret").chmod(0o600)
        self.backup()
        self.assertIn("warnings:          none", self.a("status"))


if __name__ == "__main__":
    unittest.main()
