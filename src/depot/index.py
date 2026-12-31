"""File listings of snapshots, cached so searches work offline."""

import gzip
import json
import re
import zlib
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import NamedTuple

from depot import local
from depot.config import CACHE, DepotError, save
from depot.restic import Snapshot

DIR = CACHE / "index"
STAMP = re.compile(r"(.{19})(?:\.(\d+))?(Z|[+-]\d\d:\d\d)$")

_loaded = {}    # listings by snapshot key; never change them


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


def _load(restic, snap):
    path = DIR / f"{snap.key}.json.gz"
    try:
        return {r[0]: Entry(*r)
                for r in json.loads(gzip.decompress(path.read_bytes()))}
    except (OSError, EOFError, ValueError, TypeError, zlib.error):
        pass        # not cached yet, or damaged
    if restic is None:
        raise DepotError("the local index is incomplete: run 'depot refresh'")
    entries = {}
    for node in restic.json_lines("ls", snap.id):
        if "type" not in node or "path" not in node:
            continue
        rel = node["path"].strip("/")
        entries[rel] = Entry(rel, node["type"], node.get("size", 0),
                             to_ns(node["mtime"]),
                             node.get("mode", 0o755) & 0o777)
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


def refresh(restic):
    homes = restic.snapshots("home")
    src = Sources(homes[-1] if homes else None, restic.snapshots("offload"))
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
    save(CACHE / "sources.json", json.dumps(data, default=str).encode())
    return src


def cached():
    try:
        data = json.loads((CACHE / "sources.json").read_text())
    except (FileNotFoundError, ValueError):
        raise DepotError("no local index yet: run 'depot refresh'") from None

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


def remote_only(src):
    """Offloaded paths of which some files are not here."""
    out = []
    for root in sorted(src.offloaded()):
        files = {p for s in src.offloads if root in s.roots
                 for p, e in listing(None, s).items()
                 if e.type != "dir" and within(p, root)}
        missing = sum(local.look(p) is None for p in files)
        if missing:
            out.append({"path": root, "files": len(files),
                        "missing": missing})
    return out


def within(path, root):
    return not root or path == root or path.startswith(root + "/")
