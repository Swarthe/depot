"""Compare the system with pacman's records, without root.

Only files whose size or date differ are hashed, which keeps a scan of the
whole system to a few seconds.
"""

import gzip
import hashlib
import multiprocessing
import os
import re
import stat
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DB = Path("/var/lib/pacman/local")
ESCAPE = re.compile(rb"\\([0-7]{3})")


def _text(raw):
    return os.fsdecode(ESCAPE.sub(lambda m: bytes([int(m[1], 8)]), raw))


def _fields(words):
    return dict(w.split(b"=", 1) for w in words if b"=" in w)


def records(package):
    """Yield (path, attributes) of the files a package installed."""
    defaults = {}
    with gzip.open(DB / package / "mtree", "rb") as f:
        for line in f:
            name, *words = line.split() or [b""]
            if name == b"/set":
                defaults = _fields(words)
            elif name.startswith(b"./") and not name.startswith(b"./."):
                attrs = defaults | _fields(words)
                if attrs.get(b"type") != b"dir":
                    yield _text(name[1:]), attrs


def _hash(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest().encode()


def altered(path, attrs):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False        # removed on purpose, or by NoExtract
    if attrs.get(b"type") == b"link":
        return (not stat.S_ISLNK(st.st_mode)
                or os.readlink(path) != _text(attrs[b"link"]))
    if not stat.S_ISREG(st.st_mode):
        return True
    if st.st_size != int(attrs[b"size"]):
        return True
    return (int(st.st_mtime) != int(float(attrs[b"time"]))
            and _hash(path) != attrs.get(b"sha256digest"))


def check(package):
    """Paths a package owns, those altered since, and the unreadable ones."""
    owned, changed, denied, real = [], [], [], {}
    for path, attrs in records(package):
        folder, _, name = path.rpartition("/")
        if folder not in real:
            real[folder] = os.path.realpath(folder)
        owned.append(f"{real[folder]}/{name}")
        try:
            if altered(path, attrs):
                changed.append(path)
        except PermissionError:
            denied.append(path)
    return package, owned, changed, denied


def scan(folders, ignored):
    """Returns altered paths with their package, added and unreadable paths,
    and the package count.

    'folders' are searched for files that belong to no package; 'ignored' says
    which of their subfolders need no search.
    """
    names = [e.name for e in os.scandir(DB) if e.is_dir()]
    owned, changed, found, denied = set(), {}, [], []
    # Not "forkserver", the default: it needs sockets, which sandboxes block.
    with ProcessPoolExecutor(
            min(8, os.cpu_count() or 1),
            mp_context=multiprocessing.get_context("spawn")) as pool:
        checks = pool.map(check, names, chunksize=16)
        for base in folders:    # while the workers are busy
            for top, dirs, files in os.walk(
                    base, onerror=lambda e: denied.append(e.filename)):
                links = [d for d in dirs if os.path.islink(f"{top}/{d}")]
                dirs[:] = [d for d in dirs if not ignored(f"{top}/{d}/")]
                found += [f"{top}/{n}" for n in files + links]
        for package, paths, altered_here, unreadable in checks:
            owned.update(paths)
            changed |= dict.fromkeys(altered_here,
                                     package.rsplit("-", 2)[0])
            denied += unreadable
    return (dict(sorted(changed.items())),
            sorted(p for p in found if p not in owned), sorted(denied),
            len(names))
