"""Compares this system with a recorded one and plans what to change."""

import filecmp
import fnmatch
import glob
import grp
import os
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

from depot import system, ui
from depot.config import DepotError

# Files elsewhere belong to packages and depend on their version.
AUTOMATIC = ("/etc/", "/usr/local/")
CLASSES = ("common", "review", "machine")
OFFICIAL = ("multilib",)    # repositories that are safe to enable


@dataclass
class Plan:
    repos: list = field(default_factory=list)
    helper: bool = False                        # build paru first
    packages: list = field(default_factory=list)
    aur: list = field(default_factory=list)
    files: dict = field(default_factory=dict)   # system path: recorded copy
    shell: str = ""
    groups: list = field(default_factory=list)
    folders: list = field(default_factory=list)
    saves: dict = field(default_factory=dict)   # folder: recorded copy
    waits: dict = field(default_factory=dict)   # step: what it waits for
    risky: list = field(default_factory=list)   # steps to look at twice
    manual: list = field(default_factory=list)  # (what, why)
    hardware: int = 0

    def automatic(self):
        return any((self.packages, self.aur, self.files, self.shell,
                    self.groups, self.folders, self.saves))

    def steps(self):
        """Every change by itself, including those that have to wait."""
        return ([f"enable the [{r}] repository" for r in self.repos]
                + [_write(p) for p in self.files]
                + ([_shell(self.shell)] if self.shell else [])
                + [_group(g) for g in self.groups]
                + [f"create {p}" for p in self.folders]
                + [f"restore {p}" for p in self.saves]
                + list(self.waits)
                + (["build paru, for AUR packages"] if self.helper else [])
                + [f"install {p}" for p in self.packages]
                + [f"install {p} from the AUR" for p in self.aur])


def _write(path):
    return f"write {path}"


def _group(name):
    return f"join group {name}"


def _shell(path):
    return f"set login shell to {path}"


def _read(record, name):
    try:
        return (record / name).read_text(
            errors="surrogateescape").splitlines()
    except FileNotFoundError:
        return []


def _user(record):
    pairs = (x.split(" ", 1) for x in _read(record, "user.txt") if " " in x)
    return dict(pairs)


def _status(copy, real):
    """None if equal, else how the live file differs from the record."""
    if not os.path.lexists(real):
        return "missing"
    if copy.is_symlink() or real.is_symlink():
        same = (copy.is_symlink() and real.is_symlink()
                and os.readlink(copy) == os.readlink(real))
        return None if same else "differs"
    if not real.is_file():
        return "differs"
    if not os.access(real, os.R_OK):
        return "unreadable here"
    return None if filecmp.cmp(copy, real, shallow=False) else "differs"


def _recorded_files(record):
    for group in CLASSES:
        base = record / group
        for copy in sorted(p for p in base.rglob("*")
                           if p.is_symlink() or p.is_file()):
            yield Path("/") / copy.relative_to(base), copy


def _personal(copy, real, theirs, mine):
    """Why a file is tied to the other machine's name or user, if it is."""
    for key in ("hostname", "name"):
        old = theirs.get(key)
        if not old or old == mine.get(key):
            continue
        if copy.is_symlink():
            text = f"{real.name} {os.readlink(copy)}"
        else:
            text = real.name + copy.read_bytes().decode(errors="replace")
        if re.search(rf"(?<![\w-]){re.escape(old)}(?![\w-])", text):
            return f"mentions '{old}' from the other laptop"
    return None


def _named(name, only):
    return any(fnmatch.fnmatchcase(name, p) for p in only)


def targets(words):
    """Turn arguments into patterns: a path, shell, groups or a package."""
    return [w if w.startswith(("/", "package:")) or w in ("shell", "groups")
            else f"package:{w}" for w in words]


def make_plan(source, here=None, only=(), extra=()):
    """What to do; 'only' limits it to items the user named.

    Named items are applied even if they would otherwise be left out. 'here'
    is a record of this system, or None to compare it with its own record.
    """
    record = system.BASE / source
    if not record.is_dir():
        raise DepotError(f"there is no record of {source}")
    table, plan = system.rules(), Plan()
    theirs, mine = _user(record), system.user()
    installed = set(system.lines("pacman", "-Qq"))
    _plan_packages(plan, record, here, table, only, installed)
    _plan_files(plan, record, table, theirs, mine, only, installed)
    _plan_user(plan, theirs, mine, only)
    if here:
        _plan_saves(plan, source, extra, only)
    if only:
        return plan
    if here:
        _plan_extras(plan, record, here, table)
    if (record / "root").exists():
        plan.manual.append((f"root-only files in {record / 'root'}",
                            "compare with: sudo diff -r"))
    for name in _read(record, "not-copied.txt"):
        if (system.classify(name, table) == "common"
                and here and name not in _read(here, "not-copied.txt")):
            plan.manual.append((name, "changed there, too large to record"))
    return plan


def _plan_packages(plan, record, here, table, only, installed):
    known = set(system.lines("pacman", "-Slq"))
    enabled = system.lines("pacman-conf", "--repo-list")
    origins = dict(x.split() for x in _read(record, "repos.txt"))
    wanted = {}
    for name in ("packages", "aur"):
        for suffix in ("", "-machine"):
            for p in _read(record, f"{name}{suffix}.txt"):
                wanted[p] = name
    for p, origin in sorted(wanted.items()):
        if p in installed or only and not _named("package:" + p, only):
            continue
        group = "common" if only else system.classify("package:" + p, table)
        if group == "machine":
            plan.hardware += 1
        elif group == "skip":
            pass
        elif p in known:
            plan.packages.append(p)
        elif origins.get(p) in OFFICIAL and origins[p] not in enabled:
            plan.packages.append(p)
            if origins[p] not in plan.repos:
                plan.repos.append(origins[p])
        elif origin == "aur":
            plan.aur.append(p)
        else:
            repo = origins.get(p)
            plan.manual.append((f"package {p}", f"comes from [{repo}], "
                                "which is not enabled in pacman.conf"
                                if repo and repo not in enabled else
                                "not in this system's repositories"))
    extra = [p for name in ("packages", "aur")
             for p in (_read(here, f"{name}.txt") if here else [])
             if p not in wanted
             and system.classify("package:" + p, table) == "common"]
    if extra and not only:
        plan.manual.append(("installed only here: " + " ".join(extra),
                            "keep or remove"))
    if plan.aur and not helper():
        plan.helper = True
        plan.aur = [p for p in plan.aur if p != "paru"]


def helper():
    return shutil.which("paru") or shutil.which("yay")


def _plan_files(plan, record, table, theirs, mine, only, installed):
    links, coming = {}, {*plan.packages, *plan.aur}
    owners = dict(x.split("\t") for x in _read(record, "owners.txt"))
    for real, copy in _recorded_files(record):
        group = system.classify(str(real), table)
        if group in ("skip", "list") and not only:
            continue
        status = _status(copy, real)
        if status is None:
            continue
        if only:
            if _named(str(real), only):
                plan.files[real] = copy
                if group != "common":
                    plan.risky.append(_write(real))
            continue
        if group == "machine":
            plan.hardware += 1
        elif group == "review":
            plan.manual.append((str(real), f"{status}; a mistake can cost "
                                "you login, boot or network"))
        elif not str(real).startswith(AUTOMATIC):
            plan.manual.append((str(real), f"{status}; belongs to a "
                                "package"))
        elif (owner := owners.get(str(real), real)) not in {real, *installed}:
            # pacman refuses to install over files that are there already.
            if coming:      # possibly as a dependency
                plan.waits[_write(real)] = f"package {owner}"
            else:
                plan.manual.append((str(real), f"belongs to {owner}, which "
                                    "is not installed"))
        elif status == "unreadable here":
            plan.manual.append((str(real), "cannot be compared without "
                                "root"))
        elif why := _personal(copy, real, theirs, mine):
            plan.manual.append((str(real), why))
        elif copy.is_symlink():
            links[real] = copy
        elif real.is_dir():
            plan.manual.append((str(real), "is a folder here"))
        else:
            plan.files[real] = copy
    for real, copy in links.items():
        target = Path(os.path.normpath(real.parent / os.readlink(copy)))
        if target.exists() or target in plan.files:
            plan.files[real] = copy
        elif coming:
            plan.waits[_write(real)] = str(target)
        else:
            plan.manual.append((str(real), f"points to {target}, which is "
                                "not installed here"))


def _plan_user(plan, theirs, mine, only):
    shell = theirs.get("shell")
    if shell and shell != mine["shell"] and (not only or "shell" in only):
        if os.access(shell, os.X_OK):
            plan.shell = shell
        elif plan.packages or plan.aur:
            plan.waits[_shell(shell)] = "its package"
        else:
            plan.manual.append((f"login shell {shell}", "not installed"))
    if only and "groups" not in only:
        return
    for name in theirs.get("groups", "").split():
        if name in mine["groups"].split() or name == theirs.get("name"):
            continue
        try:
            grp.getgrnam(name)
            plan.groups.append(name)
        except KeyError:
            if plan.packages or plan.aur:
                plan.waits[_group(name)] = "its package"
                continue
            plan.manual.append((f"group {name}", "does not exist here"))


def _plan_saves(plan, source, patterns, only):
    """Personal data outside home, once its program has made room for it."""
    root, waiting = system.EXTRA / source, []
    copies = [Path(p) for pattern in patterns
              for p in sorted(glob.glob(f"{root}{pattern}"))]
    for copy in copies:
        target = Path("/") / copy.relative_to(root)
        top = Path(*target.parts[:3])       # such as /opt/steam
        if only and not _named(str(target), only):
            continue
        if not top.exists() and top not in plan.folders:
            plan.folders.append(top)
        if target.exists():
            if only:
                plan.saves[target] = copy
            elif not _same_tree(copy, target):
                plan.manual.append(
                    (str(target), "exists here too. Apply it by name to use "
                     "the recorded one; the current one is kept aside"))
        elif target.parent.exists() or target.parent == top:
            plan.saves[target] = copy
        else:
            waiting.append(str(target))
    if waiting:
        plan.manual.append(
            (f"{len(waiting)} game saves: " + " ".join(waiting),
             "start each game once, close it, then apply its folder by name"))


def _same_tree(a, b):
    for top, _, files in os.walk(a):
        for name in files:
            one = os.path.join(top, name)
            two = os.path.join(b, os.path.relpath(one, a))
            try:
                x, y = os.lstat(one), os.lstat(two)
            except OSError:
                return False
            if (x.st_size, x.st_mtime_ns) != (y.st_size, y.st_mtime_ns):
                return False
    return True


def _plan_extras(plan, record, here, table):
    """Files altered here that the other machine does not have."""
    there = {real for real, _ in _recorded_files(record)}
    for real, _ in _recorded_files(here):
        if (real not in there and "/etc/fonts/conf.d/" not in str(real)
                and system.classify(str(real), table) == "common"):
            plan.manual.append((str(real), "exists or is changed only here"))


def show(plan, record):
    ui.say("can be applied automatically:")
    items = [f"enable the [{r}] repository" for r in plan.repos]
    if plan.packages:
        items.append(f"install {ui.count(len(plan.packages), 'package')}: "
                     + " ".join(plan.packages))
    if plan.helper:
        items.append("build paru, for AUR packages")
    if plan.aur:
        items.append(f"install {ui.count(len(plan.aur), 'AUR package')}: "
                     + " ".join(plan.aur))
    items += [f"{'replace' if os.path.lexists(p) else 'add    '} {p}"
              for p in plan.files]
    if plan.shell:
        items.append(f"set login shell to {plan.shell}")
    if plan.groups:
        items.append("join groups " + ", ".join(plan.groups))
    items += [f"create {p}" for p in plan.folders]
    items += [f"restore {p}" for p in plan.saves]
    ui.show(items or ["nothing"], 200)
    if plan.waits:
        ui.say("then, if what they need gets installed:")
        ui.show([f"{step} (needs {what})"
                 for step, what in plan.waits.items()], 200)
    if plan.manual:
        ui.say("needs you:")
        ui.show([f"{what}: {why}" for what, why in plan.manual], 200)
        ui.say(f"recorded copies:       {ui.tilde(record)}/CLASS/PATH\n"
               "apply one anyway:      depot system apply PATH\n"
               "silence one for good:  depot system ignore PATH")
    if plan.hardware:
        ui.say(f"({plan.hardware} hardware-specific differences left out)")


def as_json(plan):
    data = asdict(plan)
    data["files"] = [str(p) for p in plan.files]
    data["saves"] = [str(p) for p in plan.saves]
    data["folders"] = [str(p) for p in plan.folders]
    data["manual"] = [{"item": a, "why": b} for a, b in plan.manual]
    return data
