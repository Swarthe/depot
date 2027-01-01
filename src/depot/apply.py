"""Bring this system in line with a recorded one.

Only steps that are safe to repeat on any machine are automatic. Everything
else is listed for the user, except hardware-specific items, which are only
counted. Steps run in dependency order, see run().
"""

import io
import os
import re
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

from depot import consent, system, ui
from depot.config import CACHE, CONFIG, DATA, DepotError, Options
from depot.plan import helper, make_plan, show, targets

# Needed before packages: their hooks, and how AUR packages are built.
EARLY = ("/usr/local/", "/etc/pacman.d/hooks/", "/etc/makepkg.conf")
AUR = "https://aur.archlinux.org/paru.git"
TITLE = "change this system:"


def _sudo(*cmd, **kwargs):
    if not _try(*cmd, **kwargs):
        raise DepotError(f"'sudo {' '.join(cmd[:3])}' failed; what was done "
                         "so far stays, and apply can be repeated")


def _try(*cmd, **kwargs):
    consent.go_on()
    return ui.sudo(*cmd, **kwargs).returncode == 0


def _run(cmd, cwd=None):
    consent.go_on()
    return subprocess.run(cmd, cwd=cwd, env=ui.sudo_env()).returncode == 0


def _keep(path, saved):
    """Copy a file aside before it is replaced."""
    if path.is_dir() and not path.is_symlink():
        raise DepotError(f"{path} is a folder here, move it first")
    if os.path.lexists(path) and os.access(path, os.R_OK):
        old = saved / str(path).lstrip("/")
        old.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, old, follow_symlinks=False)


def write_files(files, saved):
    """Write files as root in one step. Existing folders are not touched."""
    if not files:
        return
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as tar:
        for real, copy in files.items():
            _keep(real, saved)
            info = tar.gettarinfo(copy, arcname=str(real).lstrip("/"))
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mode &= 0o755
            if info.isfile():
                with open(copy, "rb") as f:
                    tar.addfile(info, f)
            else:
                tar.addfile(info)
    _sudo("tar", "-C", "/", "-xpf", "-", input=data.getvalue())


def with_repos(text, repos):
    """pacman.conf with the given repositories enabled."""
    for repo in repos:
        block = f"[{repo}]\nInclude = /etc/pacman.d/mirrorlist\n"
        text, found = re.subn(
            rf"^#\s*\[{repo}\]\n#\s*Include\s*=.*\n", block, text,
            flags=re.M)
        if not found:
            text = text.rstrip("\n") + "\n\n" + block
    return text


def enable_repos(repos, saved):
    conf, new = Path("/etc/pacman.conf"), CACHE / "pacman.conf"
    new.parent.mkdir(parents=True, exist_ok=True)
    new.write_text(with_repos(conf.read_text(), repos))
    new.chmod(0o644)
    write_files({conf: new}, saved)
    _sudo("pacman", "-Sy")


def build_helper(quiet):
    folder = CACHE / "paru"
    shutil.rmtree(folder, ignore_errors=True)
    folder.parent.mkdir(parents=True, exist_ok=True)
    if not (_try("pacman", "-S", "--needed", *quiet, "base-devel", "git")
            and _run(["git", "clone", "--depth=1", AUR, str(folder)])
            and _run(["makepkg", "-si", *quiet], folder)):
        ui.say("warning: paru could not be built, AUR packages are left")


def install(names, attempt):
    """All at once, else one by one, so that one failure stops no other."""
    if not names or attempt(names):
        return
    there = set(system.lines("pacman", "-Qq"))
    for name in [n for n in names if n not in there]:
        if not attempt([name]):
            ui.say(f"warning: {name} was not installed")


def finish(plan, names):
    steps = []
    if names & {"/etc/locale.gen", "/etc/locale.conf"}:
        steps.append(("locale-gen",))
    if any(n.startswith("/etc/systemd/system/") for n in names):
        steps.append(("systemctl", "daemon-reload"))
    if any(n.startswith("/etc/sysctl.d/") for n in names):
        steps.append(("sysctl", "--quiet", "--system"))
    user = system.user()["name"]
    if plan.shell:
        steps.append(("usermod", "-s", plan.shell, user))
    if plan.groups:
        steps.append(("usermod", "-aG", ",".join(plan.groups), user))
    for step in steps:
        if not _try(*step):
            ui.say("warning: failed: sudo " + " ".join(step))


def restore_saves(plan, saved):
    for folder in plan.folders:
        _sudo("install", "-d", "-o", str(os.getuid()), "-g",
              str(os.getgid()), str(folder))
    for target, copy in plan.saves.items():
        if target.exists():
            old = saved / str(target).lstrip("/")
            old.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(target, old)
        shutil.copytree(copy, target, symlinks=True)


def run(plan, replan, upgrade, quiet):
    """Carry out a plan so that nothing runs before what it depends on."""
    saved = DATA / "replaced" / time.strftime("%Y-%m-%d_%H%M%S")
    if plan.repos:
        enable_repos(plan.repos, saved)
    # Other files wait: pacman refuses to install over files it does not own.
    early = {p: c for p, c in plan.files.items() if str(p).startswith(EARLY)}
    write_files(early, saved)
    names = {str(p) for p in early}
    if upgrade:
        _sudo("pacman", "-Syu", *quiet)
    install(plan.packages, lambda names: _try(
        "pacman", "-S", "--needed", *quiet, *names))
    if plan.helper:
        build_helper(quiet)
    if helper():
        install(plan.aur, lambda names: _run(
            [helper(), "-S", "--needed", *quiet, *names]))
    # Packages bring files, groups, shells and link targets.
    plan = replan()
    consent.approve(TITLE, plan.steps(), root=True, risky=plan.risky)
    write_files(plan.files, saved)
    finish(plan, names | {str(p) for p in plan.files})
    restore_saves(plan, saved)
    if saved.exists():
        ui.say("replaced files were kept in", saved)


def apply(source, machine, words=(), extra=(), upgrade=False, yes=False):
    if source == machine:
        raise DepotError("this is the only record; run apply on another "
                         "laptop, or choose one with --from")
    with system.current() as here:
        _apply(source, here, targets(words), extra, upgrade, yes)
    if Options.dry_run:
        return
    system.capture(machine)
    ui.say("\nleft over; log in again for a new shell, groups and services")
    show(make_plan(source, system.BASE / machine, targets(words), extra),
         system.BASE / source)


def _apply(source, here, only, extra, upgrade, yes):
    def replan():
        return make_plan(source, here, only, extra)

    plan = replan()
    show(plan, system.BASE / source)
    if only and not (plan.automatic() or plan.waits or plan.manual):
        ui.say(f"nothing to do for {', '.join(only)}: not in the record, or "
               "already the same here")
    if not plan.automatic() and not upgrade:
        return
    if upgrade:
        ui.say("--upgrade: the whole system is upgraded as well")
    elif plan.packages:
        ui.say("note: packages are installed without a system upgrade. If "
               "pacman's lists are old,\nthis can fail or mismatch "
               "libraries; add --upgrade to upgrade everything too.")
    if plan.risky:
        ui.say("warning: these can lock you out or belong to other hardware; "
               "keep a root shell open:")
        ui.show(plan.risky, 200)
    consent.approve(TITLE, (["upgrade all packages"] if upgrade else [])
                    + plan.steps(), root=True, risky=plan.risky)
    if ui.dry("nothing was applied"):
        return
    # pacman cannot ask without a terminal, and the user has seen the list.
    quiet = ["--noconfirm"] if yes or Options.headless else []
    run(plan, replan, upgrade, quiet)


def ignore(pattern):
    """Treat matching files or packages as hardware-specific from now on."""
    if not pattern.startswith(("/", "package:")):
        raise DepotError("give a full path or package:NAME; * is a wildcard")
    path = CONFIG / "system.txt"
    if ui.dry(f"{pattern} would no longer be reported or applied"):
        return
    line = f"machine  {pattern}\n"
    old = path.read_text() if path.exists() else (
        "# Own rules, read before rules/system.txt in the depot project.\n")
    if line not in old:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(old + line)
    ui.say(f"{pattern} is still recorded, but no longer reported or applied")
