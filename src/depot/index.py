"""File listings of snapshots, cached so searches work offline."""

import gzip
import json
import os
import re
import sys
import time
import zlib
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import NamedTuple

from depot import config, local, session, ui
from depot.config import CACHE, DepotError, Locked, save
from depot.restic import HOST, SILENT, Restic, Snapshot

DIR, SOURCES = CACHE / "index", CACHE / "sources.json"
# Seconds to wait for the storage, and until it is asked again if it is silent
WAIT, PAUSE = 4, 300
STAMP = re.compile(r"(.{19})(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$")

_loaded = {}    # listings by snapshot key; never change them
_asked = False  # whether this process has asked for a newer list


class NoList(DepotError):
    pass


class Entry(NamedTuple):
    path: str
    type: str
    size: int
    mtime: int      # nanoseconds
    mode: int       # permissions


def to_ns(stamp):
    base, frac, zone = STAMP.match(stamp).groups()
    seconds = int(datetime.fromisoformat(base + zone).timestamp())
    return seconds * 10**9 + int((frac or "0").ljust(9, "0"))


def listing(restic, snap):
    """Entries of a snapshot, by path relative to home."""
    if snap.key not in _loaded:
        _loaded[snap.key] = _load(restic, snap)
    return _loaded[snap.key]


def entry(node):
    """From what restic tells about a file or folder."""
    return Entry(node["path"].strip("/"), node["type"], node.get("size", 0),
                 to_ns(node["mtime"]), node.get("mode", 0o755) & 0o777)


def every(restic, pattern, *flags):
    """What matches in all backups, as (snapshot, entry), oldest first."""
    tags = ("home", "offload", "released")
    snaps = {s.id: s for tag in tags for s in restic.snapshots(tag)}
    found = next(restic.json_lines(
        "find", "--host", HOST, *(x for t in tags for x in ("--tag", t)),
        *flags, pattern), None) or []
    for hit in sorted((x for x in found if x["snapshot"] in snaps),
                      key=lambda x: snaps[x["snapshot"]].time):
        for node in hit["matches"]:
            yield snaps[hit["snapshot"]], entry(node)


def _load(restic, snap):
    path = DIR / f"{snap.key}.json.gz"
    try:
        return {r[0]: Entry(*r)
                for r in json.loads(gzip.decompress(path.read_bytes()))}
    except (OSError, EOFError, ValueError, TypeError, zlib.error):
        pass        # not cached yet, or damaged
    if restic is None:
        raise NoList("the list of files is incomplete")
    entries = {}
    for node in restic.json_lines("ls", snap.id):
        if "type" in node and "path" in node:
            e = entry(node)
            entries[e.path] = e
    rows = json.dumps(list(entries.values()))
    save(path, gzip.compress(rows.encode(), 3))
    return entries


@dataclass
class Sources:
    home: Snapshot | None
    offloads: list

    def offloaded(self):
        """Newest snapshot for each offloaded path."""
        return {root: s for s in self.offloads for root in s.roots}


def sources(restic):
    homes = restic.snapshots("home")
    return Sources(homes[-1] if homes else None, restic.snapshots("offload"))


def refresh(restic):
    """Download the listings that are missing here, and drop old ones."""
    src = sources(restic)
    for key in _loaded.keys() - {s.key for s in [src.home, *src.offloads]
                                 if s}:
        del _loaded[key]
    live = [s for s in [src.home, *src.offloads] if s]
    for snap in live:
        listing(restic, snap)
    keep = {f"{s.key}.json.gz" for s in live}
    if DIR.exists():
        for old in DIR.iterdir():
            if old.name not in keep:
                old.unlink()
    data = {"home": src.home and asdict(src.home),
            "offloads": [asdict(s) for s in src.offloads]}
    save(SOURCES, json.dumps(data, default=str).encode())
    return src


def latest(work):
    """Returns work(sources), for the list that the storage has now.

    It is asked while the saved list is worked on. If it does not answer
    within seconds, or that would take a password, the saved list has to do.
    So 'work' may run twice, and must not print or change anything.
    """
    known = cached()
    if not known:
        return work(refresh(_reader()))
    with _question() as answer:
        done = _attempt(work, known)
        problem, restic = answer()
    if problem:
        _settle(problem)
    elif restic and sources(restic) == known:
        os.utime(SOURCES)
    elif restic:
        ui.say("note: the backup has changed; updating the list of files",
               stream=sys.stderr)
        try:
            return work(refresh(restic))
        except DepotError as e:
            _settle(str(e))
    return done()


@contextmanager
def _question():
    """Ask once in this process; gives a function that returns what went
    wrong, or else what knows the new list."""
    global _asked
    first, _asked = not _asked, True
    problem = restic = None
    if first and 0 <= time.time() - _changed(SILENT) < PAUSE:
        problem = "offline"
    elif first:
        try:
            restic = _reader()
        except Locked:
            problem = "locked"
    if not restic:
        yield lambda: (problem, None)
        return
    with restic.asking(WAIT) as answer:
        yield lambda: (answer(), restic)


def _reader():
    return Restic(config.load(), session.passphrase(ask=False), lock=False)


def _attempt(work, src):
    """Do the work, but keep an error until the result is asked for."""
    try:
        result = work(src)
        return lambda: result
    except NoList:
        return lambda: work(refresh(_reader()))
    except DepotError as e:
        error = e

    def fail():
        raise error
    return fail


def _changed(path):
    return path.stat().st_mtime if path.exists() else 0


def _settle(problem):
    stamp = datetime.fromtimestamp(_changed(SOURCES))
    ui.say(f"note: {problem}; using the list of files of {stamp:%F %H:%M}",
           stream=sys.stderr)


def cached():
    """The saved list, or None."""
    try:
        data = json.loads(SOURCES.read_text())
    except (FileNotFoundError, ValueError):
        return None

    def load(d):
        return Snapshot(**d | {"time": datetime.fromisoformat(d["time"])})

    return Sources(data["home"] and load(data["home"]),
                   [load(d) for d in data["offloads"]])


def merged(restic, src):
    """Everything retrievable: the current home plus offloaded paths."""
    out = {}
    for snap in src.offloads:
        entries = listing(restic, snap)
        for root in snap.roots:
            out |= {p: e for p, e in entries.items() if within(p, root)}
    if src.home:
        out |= listing(restic, src.home)
    return out


def held(restic, src):
    """Files that an offload keeps for good, by path."""
    out = {}
    for snap in src.offloads:
        for path, e in listing(restic, snap).items():
            if e.type != "dir" and any(within(path, r) for r in snap.roots):
                out.setdefault(path, []).append(e)
    return out


def offloaded(src):
    """Offloaded paths, and how many of their files are not here."""
    out = []
    for root in sorted(src.offloaded()):
        files = {p for s in src.offloads if root in s.roots
                 for p, e in listing(None, s).items()
                 if e.type != "dir" and within(p, root)}
        missing = sum(local.look(p) is None for p in files)
        out.append({"path": root, "files": len(files), "missing": missing})
    return out


def within(path, root):
    return not root or path == root or path.startswith(root + "/")
