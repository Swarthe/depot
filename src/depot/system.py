"""Records how this system differs from stock Arch."""

import contextlib
import fnmatch
import glob
import grp
import io
import os
import platform
import pwd
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from depot import config, packages, ui
from depot.config import CONFIG, DATA, HOME, RULES, DepotError

BASE = DATA / "system"      # one folder per machine
EXTRA = DATA / "extra"      # personal data from outside home, per machine
ROOT_ONLY = ["/etc/sudoers", "/etc/sudoers.d", "/boot/loader"]
LARGEST = 5 * 10**6


def lines(*cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True,
                             errors="surrogateescape",
                             env=os.environ | {"LC_ALL": "C.UTF-8"})
    except FileNotFoundError:
        return []
    return out.stdout.splitlines()


def rules():
    """Ordered (class, pattern) pairs; the first match decides."""
    own = CONFIG / "system.txt"
    text = own.read_text() + "\n" if own.exists() else ""
    text += (RULES / "system.txt").read_text()
    return [tuple(line.split(None, 1)) for line in text.splitlines()
            if line.strip() and not line.startswith("#")]


def classify(name, table):
    return next((c for c, pat in table if fnmatch.fnmatchcase(name, pat)),
                "common")


def _write(dest, name, lines):
    (dest / name).write_text("".join(f"{x}\n" for x in lines),
                             errors="surrogateescape")


def user():
    me = pwd.getpwuid(os.getuid())
    names = []
    for gid in os.getgrouplist(me.pw_name, me.pw_gid):
        try:
            names.append(grp.getgrgid(gid).gr_name)
        except KeyError:
            pass
    return {"name": me.pw_name, "hostname": platform.node(),
            "shell": me.pw_shell, "groups": " ".join(sorted(names))}


def capture(machine):
    """Record this system. Keeps the previous record if anything fails."""
    dest, new = BASE / machine, BASE / f".{machine}.new"
    old = BASE / f".{machine}.old"
    if old.exists() and not dest.exists():      # cut in the middle of this
        old.rename(dest)
    shutil.rmtree(old, ignore_errors=True)
    shutil.rmtree(new, ignore_errors=True)
    try:
        new.mkdir(parents=True)
        _record(new)
        if (dest / "root").exists():
            shutil.copytree(dest / "root", new / "root", symlinks=True)
    except Exception as e:
        shutil.rmtree(new, ignore_errors=True)
        raise DepotError(f"system changes were not recorded, the previous "
                         f"record is kept: {e}") from e
    if dest.exists():
        dest.rename(old)
    new.rename(dest)
    shutil.rmtree(old, ignore_errors=True)


@contextlib.contextmanager
def current():
    """A record of this system as it is now, in a temporary folder."""
    with tempfile.TemporaryDirectory(prefix="depot-") as folder:
        _record(Path(folder))
        yield Path(folder)


def _record(dest):
    table = rules()
    native = lines("pacman", "-Qqen")
    if not native:
        raise DepotError("pacman lists no packages")
    for name, found in (("packages", native),
                        ("aur", lines("pacman", "-Qqem"))):
        special = [p for p in found
                   if classify("package:" + p, table) == "machine"]
        _write(dest, f"{name}.txt", [p for p in found if p not in special])
        _write(dest, f"{name}-machine.txt", special)

    explicit = set(lines("pacman", "-Qqe"))
    _write(dest, "repos.txt",
           [f"{x.split()[1]} {x.split()[0]}" for x in lines("pacman", "-Sl")
            if x.split()[1] in explicit])

    changed, added, denied, count = packages.scan(
        ["/etc", "/usr"], lambda d: classify(d, table) == "skip")
    if count < len(native):
        raise DepotError("pacman's records are incomplete")
    listed = []
    _write(dest, "owners.txt", [f"{p}\t{o}" for p, o in changed.items()])
    for name in [*changed, *added]:
        group = classify(name, table)
        if group == "skip":
            continue
        if group == "list" or os.lstat(name).st_size > LARGEST:
            listed.append(name)
            continue
        target = dest / group / name.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(name, target, follow_symlinks=False)
        except PermissionError:
            denied.append(name)
    _write(dest, "not-copied.txt", listed)
    _write(dest, "unreadable.txt",
           sorted(n for n in set(denied) if classify(n, table) != "skip"))
    _write(dest, "opt.txt", sorted(os.listdir("/opt")))
    _write(dest, "user.txt", [f"{k} {v}" for k, v in user().items()])
    for name, folders in (
            ("units", ["/etc/systemd/system"]),
            ("units-user", ["/etc/systemd/user",
                            HOME / ".config/systemd/user"])):
        _write(dest, f"{name}.txt", sorted(
            {p.name for d in folders for p in Path(d).glob("*.wants/*")}))
    _write(dest, "models.txt",
           [f"{p.stat().st_size}\t{p.relative_to(HOME)}"
            for d in config.load()["models"]
            for p in sorted((HOME / d).rglob("*"))
            if p.is_file()])


def _root_names(machine):
    path = BASE / machine / "unreadable.txt"
    listed = path.read_text().splitlines() if path.exists() else []
    return sorted({n for n in listed if n.startswith("/etc/")} | {*ROOT_ONLY})


def root_state(machine):
    """What shows without root whether the root-only files have changed."""
    found = {}
    for name in _root_names(machine):
        with contextlib.suppress(OSError):
            st = os.lstat(name)
            found[name] = [st.st_mtime_ns, st.st_size]
    return found


def capture_root(machine):
    """Add the root-only files, read through sudo."""
    dest = BASE / machine
    names = [n.lstrip("/") for n in _root_names(machine)]
    out = ui.sudo("tar", "-C", "/", "--ignore-failed-read", "-cf", "-",
                  *names, stdout=subprocess.PIPE)
    new = dest / ".root.new"
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(mode=0o700)
    if out.stdout:
        with tarfile.open(fileobj=io.BytesIO(out.stdout)) as tar:
            for member in tar:
                member.mode |= 0o700 if member.isdir() else 0o600
                tar.extract(member, new, filter="tar")
    if not any(new.iterdir()):
        new.rmdir()
        raise DepotError("could not read the root-only files; any earlier "
                         "copy is kept")
    shutil.rmtree(dest / "root", ignore_errors=True)
    new.rename(dest / "root")


def mirror(machine, patterns):
    """Copy personal data from outside home, only what has changed.

    Copies whose source is not on this machine stay as they are.
    """
    for pattern in patterns:
        for source in sorted(glob.glob(pattern)):
            _mirror(Path(source), EXTRA / machine / source.lstrip("/"))


def _mirror(source, target):
    names = set()
    try:
        items = list(os.scandir(source))
    except OSError as e:
        ui.say(f"warning: not copied, any earlier copy is kept: {e}")
        return
    target.mkdir(parents=True, exist_ok=True)
    for item in items:
        names.add(item.name)
        copy = target / item.name
        if item.is_dir(follow_symlinks=False):
            if copy.is_symlink() or copy.is_file():
                copy.unlink()
            _mirror(Path(item.path), copy)
            continue
        if not (item.is_symlink() or item.is_file()):
            continue
        st = item.stat(follow_symlinks=False)
        if os.path.lexists(copy):
            old = copy.lstat()
            if ((old.st_mode, old.st_size, old.st_mtime_ns)
                    == (st.st_mode, st.st_size, st.st_mtime_ns)):
                continue
        new = copy.with_name(copy.name + ".depot-new")
        try:
            shutil.copy2(item.path, new, follow_symlinks=False)
        except OSError as e:
            ui.say(f"warning: not copied, any earlier copy is kept: {e}")
            continue
        if copy.is_dir() and not copy.is_symlink():
            shutil.rmtree(copy)
        new.replace(copy)
    for old in set(os.listdir(target)) - names:
        _discard(target / old)


def _discard(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def recorded(machine):
    """The record to compare with: another machine's if there is one."""
    names = sorted(p.name for p in BASE.iterdir()
                   if not p.name.startswith(".")) if BASE.exists() else []
    others = [n for n in names if n != machine] or names
    if len(others) != 1:
        raise DepotError("choose a record with --from: "
                         + (", ".join(names) or "none exist yet"))
    return others[0]
