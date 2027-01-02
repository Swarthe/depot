"""Thin interface to the restic binary."""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from functools import cached_property
from pathlib import Path
from urllib.parse import quote, unquote

from depot import config, progress, session, ui
from depot.config import (CACHE, CONFIG, HOME, RULES, DepotError, Locked,
                          Options)

HOST = "depot"
# Exit codes of restic
LOCKED, WRONG, INTERRUPTED = 11, 12, 130
# Seconds without an answer until depot says so, and until it gives up
NOTICE, PATIENCE = 10, 60
SILENT = CACHE / "silent"   # made when the storage did not answer a question
# Cannot change the repository or local files; the rest needs approval.
HARMLESS = ("cat", "check", "diff", "dump", "find", "help", "list", "ls",
            "mount", "snapshots", "stats", "version")
READ_ONLY = ("cat", "check", "find", "ls", "restore", "snapshots")


def rule_files():
    """What to skip: depot's rules and the user's own."""
    files = [RULES / "exclude.txt", CONFIG / "exclude.txt"]
    return [f for f in files if f.exists()]


def rule_args():
    return [x for f in rule_files() for x in ("--exclude-file", str(f))] + [
        "--exclude-caches", "--exclude-if-present", ".nobackup"]


def last_words(data):
    """restic's messages, which are JSON lines after some commands."""
    lines = (data or b"").decode(errors="replace").splitlines()
    for i, line in enumerate(lines):
        with contextlib.suppress(ValueError, KeyError, TypeError):
            lines[i] = json.loads(line)["message"]
    return "\n".join(lines)


def patient(cmd, timeout, **kwargs):
    """Like subprocess.run, but says when there is no answer for a while."""
    with subprocess.Popen(cmd, **kwargs) as job:
        try:
            try:
                out = job.communicate(timeout=min(NOTICE, timeout))
            except subprocess.TimeoutExpired:
                ui.say("no answer yet from the storage; still trying",
                       stream=sys.stderr)
                out = job.communicate(timeout=max(timeout - NOTICE, 0))
        except BaseException:
            job.kill()
            raise
    return subprocess.CompletedProcess(cmd, job.returncode, *out)


def own_folder(address):
    """The repository, if it is a folder inside home."""
    if ":" in address or not Path(address).is_relative_to(HOME):
        return None
    return Path(address)


def skipped_folders(cfg):
    """Folders that the settings skip, besides the rules."""
    own = own_folder(cfg["repository"])
    return config.names_only(cfg) + ([own] if own else [])


@dataclass
class Snapshot:
    id: str
    key: str        # stable when tags change, unlike id
    time: datetime
    tags: list

    @property
    def roots(self):
        """Offloaded paths, relative to home, that this snapshot keeps."""
        return [unquote(t[3:], errors="surrogateescape")
                for t in self.tags if t.startswith("at=")]

    def _tag(self, name):
        return next((t[len(name) + 1:] for t in self.tags
                     if t.startswith(name + "=")), None)

    @property
    def machine(self):
        return self._tag("machine") or "unknown"

    @property
    def laptop(self):
        return self._tag("laptop")

    @property
    def released(self):
        return date.fromisoformat(self._tag("on") or f"{self.time:%F}")


def parse(found):
    """Snapshots from restic's list, oldest first."""
    return sorted((Snapshot(s["id"], s.get("original") or s["id"],
                            datetime.fromisoformat(s["time"]),
                            s.get("tags") or []) for s in found or []),
                  key=lambda s: s.time)


def root_tag(rel):
    return "at=" + quote(os.fsencode(rel))


def escape(rel):
    """Quote a relative path for use as an anchored restic pattern."""
    return "/" + re.sub(r"([\\*?\[\]])", r"\\\1", rel)


class Restic:
    def __init__(self, cfg, password=None, keys=None, lock=True):
        self.cfg = cfg
        self.lock = lock            # needless for a mere look
        self.keys = keys
        self.password = password
        self._snapshots = None      # until a command may change them
        self._answered = False

    @cached_property
    def env(self):
        """Read once, so that a long run outlives 'unlock' and a restore of
        the settings."""
        env = os.environ | (config.credentials() if self.keys is None
                            else self.keys)
        if self.password is None:
            self.password = session.passphrase()
        env["RESTIC_REPOSITORY"] = self.cfg["repository"]
        if not progress.live():
            env.setdefault("RESTIC_PROGRESS_FPS", "0.0083")  # every 2 min
        return env

    @contextlib.contextmanager
    def _access(self):
        """The environment for restic, and the files to pass on."""
        # The passphrase goes through a pipe, not the environment.
        env, pipe = self.env, None
        if self.password is not None:
            pipe, end = os.pipe()
            os.write(end, self.password.encode())
            os.close(end)
            env = env | {"RESTIC_PASSWORD_FILE": f"/dev/fd/{pipe}"}
            env.pop("RESTIC_PASSWORD", None)
        try:
            yield {"env": env, "cwd": HOME,
                   "pass_fds": (pipe,) if pipe else ()}
        finally:
            if pipe:
                os.close(pipe)

    def _call(self, cmd, show, timeout=None):
        try:
            with self._access() as how:
                if isinstance(show, str):
                    return self._follow([*cmd, "--json"], show, how)
                to = None if show else subprocess.PIPE
                how |= {"stdout": to, "stderr": to}
                return (patient(cmd, timeout, **how) if timeout else
                        subprocess.run(cmd, **how))
        except FileNotFoundError:
            raise DepotError("restic is not installed; 'depot init' can "
                             "do it") from None
        except subprocess.TimeoutExpired:
            raise DepotError(f"no answer from {self.cfg['repository']}; "
                             "check the network and the address") from None

    def _follow(self, cmd, name, how):
        """Like subprocess.run, with depot's own progress display."""
        if progress.live():
            how["env"] = how["env"] | {"RESTIC_PROGRESS_FPS": "4"}
        with subprocess.Popen(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, **how) as job:
            try:
                summary, failure = progress.follow(job.stdout, name)
            except BaseException as e:
                if isinstance(e, KeyboardInterrupt):
                    print("\nstopping, which can take some seconds", end="",
                          file=sys.stderr, flush=True)
                # Ctrl+C reaches restic as well. It may first finish what it
                # is sending; a lock that it leaves is removed by the next run.
                for stop, wait in ((None, 5 * isinstance(e, KeyboardInterrupt)),
                                   (job.terminate, 5), (job.kill, None)):
                    if stop:
                        stop()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        job.wait(wait)
                        break
                raise
        if job.returncode == INTERRUPTED:
            raise KeyboardInterrupt
        return subprocess.CompletedProcess(cmd, job.returncode, summary,
                                           failure.encode())

    def run(self, *args, show=False, ok=(0,), timeout=None):
        """'show' is True for restic's own output, or a name for a progress
        line, for commands that report it."""
        if args and args[0] not in READ_ONLY:
            self._snapshots = None
        cmd = ["restic"] if self.lock else ["restic", "--no-lock"]
        if self.cfg["limit_upload"]:
            cmd += ["--limit-upload", str(self.cfg["limit_upload"])]
        sys.stdout.flush()
        out = self._call([*cmd, *args], show, timeout)
        self._answered = True
        if out.returncode == LOCKED and LOCKED not in ok:
            # Only removes locks whose process is gone, e.g. after a cut.
            self._call(["restic", "unlock"], False)
            out = self._call([*cmd, *args], show)
            if out.returncode == LOCKED:
                ui.say("another depot command is using the backup; waiting "
                       "up to 2 minutes for it to finish", stream=sys.stderr)
                out = self._call([*cmd, "--retry-lock", "2m", *args], show)
        if out.returncode not in ok:
            if out.returncode == WRONG:
                raise Locked("wrong passphrase; run 'depot unlock' to type "
                             "it again")
            hint = ("\nif no other depot is running, use: depot restic "
                    "unlock --remove-all" if out.returncode == LOCKED else "")
            raise DepotError(
                f"restic {args[0]} failed (exit {out.returncode}) "
                f"{last_words(out.stderr)}".strip() + hint)
        return out

    def json_lines(self, *args, ok=(0,), timeout=None):
        """Parsed one by one: a listing of the home folder is large."""
        out = self.run(*args, "--json", ok=ok, timeout=timeout)
        return (json.loads(x) for x in io.BytesIO(out.stdout) if x.strip())

    def snapshots(self, tag):
        """Snapshots with this tag, oldest first."""
        if self._snapshots is None:
            # The first thing that most commands ask the storage.
            found = next(self.json_lines(
                "snapshots", "--host", HOST,
                timeout=None if self._answered else PATIENCE), None)
            self._snapshots = parse(found)
            SILENT.unlink(missing_ok=True)
        return [s for s in self._snapshots if tag in s.tags]

    @contextlib.contextmanager
    def asking(self, seconds):
        """Ask for the snapshots while the caller does something else. Gives a
        function that waits for the rest of the time; it returns what went
        wrong, or None once snapshots() knows the answer."""
        end = time.monotonic() + seconds
        cmd = ["restic", "--no-lock", "snapshots", "--host", HOST, "--json"]
        try:
            with self._access() as how:
                job = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, **how)
        except FileNotFoundError:
            yield lambda: "restic is not installed"
            return

        def answer():
            try:
                out, _ = job.communicate(
                    timeout=max(end - time.monotonic(), 0.5))
                if job.returncode == WRONG:
                    return "wrong passphrase"
                if not job.returncode:
                    self._snapshots = parse(json.loads(out))
                    return None
            except subprocess.TimeoutExpired:
                pass
            SILENT.parent.mkdir(parents=True, exist_ok=True)
            SILENT.touch()
            return "no answer from the storage"

        try:
            yield answer
        finally:
            if job.poll() is None:
                job.kill()
            job.communicate()

    def backup(self, rel, *tags, rules=True, name=None):
        """Back up a path; returns the snapshot and whether all was read."""
        args = ["backup", "--host", HOST, "--tag", ",".join(tags)]
        if Options.dry_run:
            args.append("--dry-run")
        out = self.run(*args, *(self.rules() if rules else []),
                       f"./{rel}" if rel else ".", show=name or rel, ok=(0, 3))
        snap = None if Options.dry_run else self.snapshots(tags[0])[-1]
        return snap, out.returncode == 0

    def rules(self):
        return rule_args() + [
            x for f in skipped_folders(self.cfg)
            for x in ("--exclude", escape(str(f).strip("/")))]

    def would_include(self, rel, like=None):
        """Local paths under rel that the exclusion rules let through.

        Only the names matter, so files that look the same in the snapshot
        'like' are not read.
        """
        known = (["--parent", like.id, "--ignore-inode", "--ignore-ctime"]
                 if like else [])
        lines = self.json_lines("backup", "--dry-run", "-vv", "--host", HOST,
                                *known, *self.rules(),
                                f"./{rel}" if rel else ".",
                                ok=(0, 3))
        return {x["item"].strip("/") for x in lines
                if x.get("message_type") == "verbose_status"
                and x.get("item")}

    def retag(self, snap, *args):
        if not Options.dry_run:
            self.run("tag", *args, snap.id)
