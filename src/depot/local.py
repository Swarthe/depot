"""Checks and changes on the local file system."""

import os
import re
import shutil
import stat
import time
from pathlib import Path

from depot import ui
from depot.config import (CONFIG, DATA, HOME, ROOT, DepotError, Options,
                          lock, save)

BASE = os.fspath(HOME)      # joining strings is far faster than Path
KINDS = {stat.S_IFREG: "file", stat.S_IFDIR: "dir", stat.S_IFLNK: "symlink",
         stat.S_IFIFO: "fifo", stat.S_IFSOCK: "socket"}


def relative(arg):
    """Path relative to home, without following a final symlink."""
    path = Path(arg).expanduser()
    path = path if path.is_absolute() else Path.cwd() / path
    path = Path(os.path.normpath(path))
    if path == HOME:
        return ""
    try:
        return str(path.relative_to(HOME))
    except ValueError:
        hint = "" if os.path.isabs(arg) else f"; did you mean ~/{arg}?"
        raise DepotError(f"{path} is outside {HOME}{hint}") from None


def look(rel):
    """lstat of a path relative to home, or None if it does not exist."""
    try:
        return os.lstat(f"{BASE}/{rel}")
    except (OSError, ValueError):
        return None


def kind(st):
    return KINDS.get(stat.S_IFMT(st.st_mode), "other")


def shown(path):
    """A path as restic's listings give it: bytes that are not UTF-8 lost."""
    return re.sub("[\udc80-\udcff]", "\ufffd", path)


def matches(entry, st):
    if entry is None or entry.type != kind(st):
        return False
    if entry.type == "dir":
        return True
    if entry.type == "file" and entry.size != st.st_size:
        return False
    return entry.mtime == st.st_mtime_ns


def same(a, b):
    """Whether two listed entries are the same version of a file."""
    return (a is not None and (a.type, a.size, a.mtime)
            == (b.type, b.size, b.mtime))


def tree_size(path):
    if path.is_symlink() or not path.is_dir():
        return path.lstat().st_size
    total = 0
    for top, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(top, name)).st_size
            except OSError:
                pass
    return total


def walk(rel, at=None):
    """Yield (relative path, lstat) for rel and all below it.

    Send True to skip descending into the directory just yielded. 'at' is
    where rel is now, if it was moved.
    """
    stack = [(rel, os.fspath(at or HOME / rel))]
    while stack:
        rel, path = stack.pop()
        st = os.lstat(path)
        skip = yield rel, st
        if skip or not stat.S_ISDIR(st.st_mode):
            continue
        try:
            names = sorted(os.listdir(path), reverse=True)
        except PermissionError as e:
            raise DepotError(f"cannot read {e.filename}") from None
        above = f"{rel}/" if rel else ""
        stack += [(above + n, f"{path}/{n}") for n in names]


def compare(rel, entries, at=None):
    """Local paths under rel that a listing lacks or holds differently."""
    absent, changed = [], []
    items = walk(rel, at)
    try:
        path, st = next(items)
        while True:
            entry = entries.get(shown(path))
            skip = entry is None and path != ""     # home is never listed
            if skip:
                absent.append(path)
            elif path and not matches(entry, st):
                changed.append(path)
            path, st = items.send(skip)
    except StopIteration:
        return absent, changed


def outside(rel, included):
    """Highest local paths under rel that are not in a set of paths."""
    folders = folders_of(included)
    found, items = [], walk(rel)
    try:
        path, _ = next(items)
        while True:
            skip = shown(path) not in included and path not in folders
            if skip:
                found.append(path)
            path, _ = items.send(skip)
    except StopIteration:
        return found


def parents(path):
    """Folders above a relative path, home itself last."""
    while path:
        path = path.rpartition("/")[0]
        yield path


def folders_of(paths):
    """All folders above any of the paths."""
    found = set()
    for path in paths:
        for top in parents(path):
            if top in found:
                break
            found.add(top)
    return found


def gone(entries, known=()):
    """Highest paths in a listing that no longer exist locally, with the
    number and size of the files lost, except those in 'known'."""
    missing, tops = {}, []
    for path in sorted(entries):    # folders before what is in them
        parent = path.rpartition("/")[0]
        if parent in missing:
            missing[path] = missing[parent]
        elif "\ufffd" not in path and look(path) is None:
            missing[path] = path
            tops.append(path)
    totals = {t: [0, 0] for t in tops}
    for path, top in missing.items():
        if entries[path].type != "dir" and path not in known:
            totals[top][0] += 1
            totals[top][1] += entries[path].size
    return totals


def removable(rel, force=False):
    if not rel:
        raise DepotError("choose folders inside home, not home itself")
    if rel.startswith(".") and "/" not in rel and not force:
        raise DepotError(f"programs may need ~/{rel}; use --force to clear "
                         "it anyway")
    path = HOME / rel
    if not os.path.lexists(path):
        raise DepotError(f"~/{rel} does not exist")
    if (path == ROOT or path in ROOT.parents) and not force:
        raise DepotError(f"~/{rel} contains depot itself; use --force to "
                         "clear it anyway")
    if (path == CONFIG or path in CONFIG.parents) and not force:
        raise DepotError(f"depot needs ~/{rel} to reach the backup; use "
                         "--force to clear it anyway")
    if path.parent.resolve() != path.parent:
        raise DepotError(f"~/{rel} is reached through a symlink")


def _fresh(name):
    """A folder name of depot's own that is not in use yet."""
    path = DATA / name / time.strftime("%Y-%m-%d_%H%M%S")
    while path.exists():
        path = path.with_name(path.name + "+")
    return path


def move_aside(rel):
    """Rename a path out of use, on the same file system, with a note of where
    it belongs. For use under the lock 'clearing'."""
    path = HOME / rel
    if DATA.is_relative_to(path):
        os.rename(path, _beside(path))
        return _beside(path)
    aside = _fresh("clearing") / "item"
    save(aside.with_name("path"), os.fsencode(rel))
    try:
        os.rename(path, aside)
    except OSError:     # another file system
        aside = _beside(path)
        os.rename(path, aside)
    return aside


def _beside(path):
    return path.with_name(f".{path.name}.depot-clearing")


def _held():
    """Each holder in 'clearing', the path it is for, and where that is."""
    for note in sorted((DATA / "clearing").glob("*/path")):
        rel = os.fsdecode(note.read_bytes())
        places = (note.with_name("item"), _beside(HOME / rel))
        yield note.parent, rel, next(filter(os.path.lexists, places), None)


def interrupted():
    """What an offload that was cut short has left aside."""
    return [(rel, aside) for _, rel, aside in _held() if aside]


def put_back(rel):
    """Undo an interrupted offload of this path."""
    if os.path.lexists(HOME / rel) or rel not in dict(interrupted()):
        return
    if Options.dry_run:
        raise DepotError(f"an interrupted offload has set ~/{rel} aside; "
                         "without -n, it is put back first")
    with lock("clearing", "another offload"):
        if aside := dict(interrupted()).get(rel):
            (HOME / rel).parent.mkdir(parents=True, exist_ok=True)
            move_back(rel, aside)
            ui.say(f"put back ~/{rel}, which an interrupted offload had set "
                   "aside")


def move_back(rel, aside):
    if os.path.lexists(HOME / rel):
        raise DepotError(f"~/{rel} was created again meanwhile; the original "
                         f"is safe in {aside}")
    os.rename(aside, HOME / rel)
    _drop_holders()


def remove(aside):
    if aside.is_dir() and not aside.is_symlink():
        for top, _, _ in os.walk(aside):    # some folders are read-only
            mode = os.lstat(top).st_mode
            if mode & 0o700 != 0o700:
                os.chmod(top, mode & 0o7777 | 0o700)
        shutil.rmtree(aside)
    else:
        aside.unlink()
    _drop_holders()


def _drop_holders():
    for holder, _, aside in list(_held()):
        if not aside:
            shutil.rmtree(holder)


def trash(rels):
    """Move paths aside, keeping their layout. Returns the trash folder."""
    dest = _fresh("trash")
    for rel in rels:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(HOME / rel, target)
    return dest


def low_space():
    """A warning if the disk or partition with home is nearly full, or None.
    Space that is reserved for root does not count as free."""
    disk = shutil.disk_usage(HOME)
    if disk.free >= disk.total * 0.15:
        return None
    share = 100 * disk.free // disk.total
    return (f"only {ui.size(disk.free)} ({share}%) free on the disk with your "
            "home folder; 'depot ls' shows sizes, 'depot offload PATH' frees "
            "space")


def leftovers():
    """depot's own folders that take space until the user empties them."""
    return {str(DATA / n): tree_size(DATA / n)
            for n in ("trash", "incoming", "replaced")
            if (DATA / n).exists() and any((DATA / n).iterdir())}
