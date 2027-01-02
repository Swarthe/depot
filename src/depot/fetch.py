"""Getting files back.

Everything is downloaded into depot's own folder first, checked, and only then
moved into place. A cut leaves home as it was, and a repeat continues. Local
files that make room go to trash.
"""

import os
import re
import shlex
import shutil
from datetime import date, datetime, time, timedelta
from pathlib import Path

from depot import config, index, local, ui
from depot.config import DATA, HOME, DepotError
from depot.index import within
from depot.restic import escape

# This laptop's own access to the repository. An older or foreign copy must
# not replace it, unless asked for by name.
OWN = (".config/depot/config.toml", ".config/depot/credentials",
       ".config/depot/passphrase")
PATTERNS = 2000     # restic compares every file with every pattern


def need_space(volume):
    free = shutil.disk_usage(HOME).free
    if volume > free:
        raise DepotError(f"needs {ui.size(volume)}, but only "
                         f"{ui.size(free)} is free")


def outermost(paths):
    found = []
    for path in sorted(paths, key=lambda p: p.split("/")):
        if not found or not within(path, found[-1]):
            found.append(path)
    return found


def ask_aside(paths, verb, yes):
    ui.show([f"{verb}  {p}" for p in paths])
    if paths:
        ui.confirm(f"Move {ui.count(len(paths), 'local item')} to depot's "
                   "trash?", yes)


def layers_of(restic, src, rel, with_offloaded):
    """Snapshots that hold rel, oldest first, and offloaded parts left out."""
    layers, left = [], []
    for snap in src.offloads:
        for root in snap.roots:
            if within(rel, root):
                layers.append((snap, rel))
            elif within(root, rel):
                (layers if with_offloaded else left).append((snap, root))
    if src.home:
        layers.append((src.home, rel))
    layers = [(s, r) for s, r in layers
              if not r or r in index.listing(restic, s)]
    return sorted(layers, key=lambda x: x[0].time), left


def remote_only(src, rel):
    """Offloaded parts of rel that the latest backup still holds, because they
    were offloaded after it or kept from it. They are not wanted back here."""
    return [root for s in src.offloads for root in s.roots
            if src.home and s.time >= src.home.time
            and root != rel and within(root, rel)]


def show_left(restic, src, rel, wanted):
    """Name the offloaded parts of rel that are neither here nor fetched."""
    left = {root for s in src.offloads for root in s.roots
            if root != rel and within(root, rel)
            and any(e.type != "dir" and within(p, root) and p not in wanted
                    and local.look(p) is None
                    for p, e in index.listing(restic, s).items())}
    for root in sorted(left):
        ui.say(f"still remote only: ~/{root}")


def deleted_hint(name):
    return ("for a deleted file, search older backups, then get it back:\n"
            f"    depot find --old {shlex.quote(name)}\n"
            "    depot pull PATH --old")


def pull(restic, rel, with_offloaded=False, yes=False):
    """Fetch what is missing, and newer versions, without deleting."""
    src = index.refresh(restic)
    layers, left = layers_of(restic, src, rel, with_offloaded)
    if not layers and not left and not rel:
        raise DepotError("there is no backup yet")
    if not layers:
        raise DepotError(f"~/{rel} is not in the latest backup" +
                         ("; parts are offloaded, add --with-offloaded"
                          if left else
                          "\n" + deleted_hint(rel.rpartition("/")[2])))
    avoid = [] if with_offloaded else remote_only(src, rel)
    wanted = {}
    for snap, root in layers:
        wanted |= {p: (snap, e) for p, e in index.listing(restic, snap).items()
                   if within(p, root) and (p not in OWN or p == rel)
                   and not any(within(p, x) for x in avoid)}
    missing, older, kept = [], [], 0
    for path, (_, e) in wanted.items():
        st = local.look(path)
        if st is None:
            missing.append(path)
        elif not local.matches(e, st):
            if local.kind(st) != e.type or e.mtime >= st.st_mtime_ns:
                older.append(path)
            else:
                kept += 1
    chosen = {p: wanted[p] for p in missing + older}
    files = [e for _, e in chosen.values() if e.type != "dir"]
    volume = sum(e.size for e in files)
    need_space(volume)
    ui.say(f"{ui.count(len(files))} to fetch ({ui.size(volume)}), "
           f"{len(older)} to replace local ones")
    if kept:
        ui.say(f"{ui.count(kept, 'local file')} newer than the backup, kept; "
               "to replace too:\n    depot pull --delete "
               + shlex.quote(str(HOME / rel)))
    show_left(restic, src, rel, wanted)
    older = outermost(older)
    ask_aside(older, "replace", yes)
    if ui.dry("nothing was fetched or moved"):
        return
    deliver(restic, chosen, HOME, older)
    ui.say(f"in place: ~/{rel}")
    if src.home and not rel:
        # Not everything here is current, so ask before the next backup.
        config.write_state(ask=True)


def pull_exact(restic, rel, with_offloaded=False, yes=False):
    """Make a path match the latest backup, deletions included."""
    src = index.refresh(restic)
    if not src.home:
        raise DepotError("there is no backup yet")
    entries = {p: e for p, e in index.listing(restic, src.home).items()
               if within(p, rel) and (p not in OWN or p == rel)}
    if not entries:
        raise DepotError(f"~/{rel} is not in the latest backup")
    avoid = [] if with_offloaded else remote_only(src, rel)
    entries = {p: e for p, e in entries.items()
               if not any(within(p, x) for x in avoid)}
    here = (restic.would_include(rel, src.home)
            if os.path.lexists(HOME / rel) else set())
    offloaded = src.offloaded()
    extra = [p for p in here
             if p not in entries and p not in OWN and within(p, rel)
             and (st := local.look(p)) and local.kind(st) != "dir"
             and not any(within(p, r) for r in offloaded)]
    missing, replace = [], []
    for path, e in entries.items():
        st = local.look(path)
        if st is None:
            missing.append(path)
        elif not local.matches(e, st):
            replace.append(path)
    chosen = {p: (src.home, entries[p]) for p in missing + replace}
    files = [e for _, e in chosen.values() if e.type != "dir"]
    volume = sum(e.size for e in files)
    need_space(volume)
    ui.say(f"{ui.count(len(files))} to fetch ({ui.size(volume)}), "
           f"{len(replace)} to replace local ones; "
           f"{ui.count(len(extra), 'local file')} to remove")
    ui.show([f"remove    {p}" for p in sorted(extra)])
    show_left(restic, src, rel, entries)
    aside = outermost({*replace, *extra})
    ask_aside(aside, "to trash", yes)
    if ui.dry("nothing was fetched or moved"):
        return
    deliver(restic, chosen, HOME, aside)
    if rel:
        ui.say(f"~/{rel} matches the latest backup")
        return
    config.write_state(base=src.home.key, ask=False)
    ui.say("this laptop matches the latest backup and is now the master")


def pull_dated(restic, rel, day, target):
    """Restore an old version next to the current files."""
    try:
        end = datetime.combine(date.fromisoformat(day) + timedelta(days=1),
                               time()).astimezone()
    except ValueError:
        raise DepotError(f"'{day}' is not a date like 2027-01-31") from None
    snaps = [s for s in restic.snapshots("home") if s.time < end]
    if not snaps:
        raise DepotError(f"no backup on or before {day}")
    snap = snaps[-1]
    if rel and rel not in index.listing(restic, snap):
        raise DepotError(f"~/{rel} is not in the backup of {snap.time:%F}, the "
                         "last one up to that day; try an earlier day\n"
                         + deleted_hint(rel.rpartition("/")[2]))
    restore(restic, rel, snap, target)


def pull_old(restic, rel, target):
    """Restore a path as in the last backup that has it."""
    restore(restic, rel, last_with(restic, rel), target)


def last_with(restic, rel):
    """The last backup that has a path."""
    found = [s for s, e in index.every(restic, escape(rel)) if e.path == rel]
    if not found:
        raise DepotError(f"~/{rel} is in no backup; to search by name:\n"
                         "    depot find --old "
                         + shlex.quote(rel.rpartition("/")[2]))
    return found[-1]


def restore(restic, rel, snap, target):
    entries = {p: e for p, e in index.listing(restic, snap).items()
               if within(p, rel)}
    target = (Path(target).absolute() if target
              else HOME / "restored" / f"{snap.time:%F}")
    chosen = {p: (snap, e) for p, e in entries.items()
              if not os.path.lexists(target / p)}
    need_space(sum(e.size for _, e in chosen.values()))
    if ui.dry(f"the version of {snap.time:%F %H:%M} would go to {target}"):
        return
    deliver(restic, chosen, target)
    ui.say(f"restored the version of {snap.time:%F %H:%M} to {target}")


def deliver(restic, chosen, base, aside=()):
    """Download chosen {path: (snapshot, entry)}, then move it below base."""
    with config.lock("incoming", "another pull"):
        _deliver(restic, chosen, base, aside)


def _deliver(restic, chosen, base, aside):
    snaps = {s.key: s for s, _ in chosen.values()}
    staged = []
    for key, snap in snaps.items():
        files = {p: e for p, (s, e) in chosen.items()
                 if s.key == key and e.type != "dir"}
        if files:
            staged.append((*download(restic, snap, files), files))
    os.sync()
    if aside:
        ui.say("moved to", local.trash(aside))
    folders = make_folders(restic, chosen, base)
    for folder, found, new, files in staged:
        for name in found:
            put(folder / name, base / name, files[local.shown(name)])
        clear(folder, new)
    for path, e in reversed(folders):
        path.chmod(e.mode)
        os.utime(path, ns=(e.mtime, e.mtime))


def download(restic, snap, files):
    """Returns the holding folder, the names in it that were asked for, and
    whether it is new rather than left by an interrupted download."""
    folder = DATA / "incoming" / snap.key[:16]
    new = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    names = config.STATE / "incoming.txt"
    patterns = narrow(index.listing(restic, snap), files)
    config.save(names, "".join(f"{_line(p)}\n" for p in patterns).encode())
    # Completes what an interrupted download left, and checks its content.
    restic.run("restore", snap.id, "--target", str(folder), "--overwrite",
               "if-changed", "--include-file", str(names), show="download")
    found = [rel for rel, st in local.walk("", folder)
             if local.matches(files.get(local.shown(rel)), st)]
    lost = files.keys() - {local.shown(p) for p in found}
    if lost:
        ui.show(sorted(lost))
        raise DepotError("these files did not arrive completely; nothing was "
                         "moved into place, run it again")
    return folder, found, new


def clear(folder, new):
    """Keep what another, interrupted download can still use."""
    if new:
        shutil.rmtree(folder)
        return
    for top, _, _ in os.walk(folder, topdown=False):
        try:
            os.rmdir(top)
        except OSError:
            pass


def narrow(listing, files):
    """The fewest paths that cover the files, within what restic can take."""
    mixed = local.folders_of(p for p, e in listing.items()
                             if e.type != "dir" and p not in files)
    found = set()
    for path in files:
        for top in local.parents(path):
            if not top or top in mixed:
                break
            path = top
        found.add(path)
    while len(found) > PATTERNS and any("/" in p for p in found):
        found = {p.rpartition("/")[0] or p for p in found}
    return sorted(found)


def _line(rel):
    """A path as a line of a restic pattern file."""
    text = escape(rel).replace("$", "$$")
    return re.sub(r"[\x00-\x1f\x7f\x85\u2028\u2029\ufffd]|\s$", "?", text)


def make_folders(restic, chosen, base):
    """Create the folders that are missing, readable for the owner only."""
    made, listings = {}, {}
    for path, (snap, entry) in sorted(chosen.items()):
        above = [*local.parents(path)][:-1][::-1]
        for rel in [*above, path] if entry.type == "dir" else above:
            full = base / rel
            if "\ufffd" in rel or rel in made or os.path.lexists(full):
                continue
            full.parent.mkdir(parents=True, exist_ok=True)
            full.mkdir(mode=0o700)
            if snap.key not in listings:
                listings[snap.key] = index.listing(restic, snap)
            made[rel] = (full, listings[snap.key][rel])
    return list(made.values())


def put(source, target, entry):
    if os.path.lexists(target):
        if not local.matches(entry, target.lstat()):
            ui.say(f"warning: {target} appeared meanwhile and was kept")
        source.unlink()
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(source, target)
    except OSError:     # another file system
        part = target.with_name(f".{target.name}.depot-part")
        shutil.copy2(source, part, follow_symlinks=False)
        os.rename(part, target)
