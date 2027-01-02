"""Operations that move data between the laptop and the repository."""

import shlex
import time
from datetime import date, datetime, timedelta, timezone

from depot import config, consent, fetch, host, index, local, system, ui
from depot.config import HOME, DepotError, Options
from depot.index import within
from depot.restic import HOST, root_tag

BIG = 500 * 10**6
ROOT_FILES = ("save the system files that only root can read; they are new or "
              "have changed")
CLEAR = ("Clear ~/{} from this laptop? The backup is then the only copy that "
         "depot knows of.")
# Days between automatic tidies. They rewrite little, as networks are slow.
TIDY, REWRITE = 30, ("--max-repack-size", "500M")


def backup(restic, yes=False):
    src, state = index.refresh(restic), config.read_state()
    me = config.laptop(restic.cfg)
    before = {}
    if src.home:
        # Own backups count as seen even if a cut kept 'base' from being set.
        if src.home.key != state.get("base") and src.home.laptop != me:
            raise DepotError(
                f"the latest backup came from '{src.home.machine}' and this "
                "laptop has not taken it over\n"
                "run 'depot pull --delete' to match it, or 'depot master' "
                "to make this laptop the master as it is")
        before = index.listing(restic, src.home)
        check_deletions(restic, before, src, state.get("ask"), yes)
    machine = restic.cfg["machine"]
    record(machine)     # may ask, so before anything that takes long
    if not src.home and not Options.dry_run:
        first = [x for x in restic.cfg["seed"] if (HOME / x).exists()]
        if first:
            ui.say(f"first {', '.join(first)}, then everything else")
        for rel in first:
            restic.backup(rel, "seed")
    if not Options.dry_run:
        system.mirror(machine, restic.cfg["extra"])
    snap, complete = restic.backup("", "home", f"machine={machine}",
                                   f"laptop={me}", name="home folder")
    if ui.dry("nothing was uploaded"):
        return complete
    config.write_state(base=snap.key, last_backup=time.time(), ask=False,
                       incomplete=not complete)
    src = index.refresh(restic)
    if before:
        report_growth(before, index.listing(restic, src.home))
    if not complete:
        ui.say("warning: the files named above could not be read and are not "
               "in this backup")
    days = restic.cfg["remind_days"]
    ui.say("backed up" + (f"; the next one is due in {days} days" if days
                          else ""))
    if complete:
        tidy_if_due(restic)
    if warning := local.low_space():
        ui.say("warning:", warning)
    return complete


def record(machine):
    """Record the system settings; a problem with that stops no backup."""
    if not host.arch():
        ui.say("system settings are not recorded on", host.name())
        return
    try:
        if not ui.dry("system changes and extra folders are not recorded"):
            system.capture(machine)
            ui.done("system settings", "recorded")
    except DepotError as e:
        ui.say("warning:", e)
        return
    now = system.root_state(machine)
    if (now == config.read_state().get("root_files")
            and (system.BASE / machine / "root").exists()):
        return
    asked = False
    try:
        asked = consent.approve(ROOT_FILES, root=True, optional=True)
        if ui.dry("would ask for your login password, to "
                  + ROOT_FILES.partition(",")[0]):
            return
        system.capture_root(machine)
        config.write_state(root_files=now)
    except DepotError as e:
        ui.say("note: system files that only root can read were not saved, the "
               f"next backup asks again: {e}")
    finally:
        if asked:       # not for the hours that an upload can take
            consent.close_sudo()


def check_deletions(restic, before, src, ask, yes):
    kept = kept_for_good(restic, src, before)
    lost = {t: v for t, v in local.gone(before, kept).items() if v[0]}
    if not lost:
        return
    files = sum(n for n, _ in lost.values())
    volume = sum(b for _, b in lost.values())
    sizes = [e.size for e in before.values() if e.type != "dir"]
    ranked = sorted(lost.items(), key=lambda kv: -kv[1][1])
    ui.say(f"{ui.count(files)} ({ui.size(volume)}) gone since the last "
           "backup, to be recorded as deleted:")
    ui.show([f"{ui.size(b):>10}  {ui.count(n):>13}  {top}"
             for top, (n, b) in ranked])
    if ask:
        ui.say("This laptop has not taken over the whole backup, so these may "
               "be files that were never fetched.")
    elif 2 * files > len(sizes) or 2 * volume > sum(sizes):
        ui.say("That is over half of the backup. Is a disk or folder missing?")
    else:
        if files > 200 or volume > 10**9:
            ui.say("Older backups still have them, for up to "
                   f"{restic.cfg['keep_monthly']} months. To get one back, or "
                   "to keep it remotely for good:\n"
                   "    depot pull PATH --old\n"
                   "    depot offload --remote PATH")
        return
    ui.say("To keep one of these remotely for good, cancel and run "
           "'depot offload --remote PATH'.")
    ui.confirm(f"Record {ui.count(files)} ({ui.size(volume)}) as deleted?",
               yes)
    ui.dry("these would be recorded as deleted")


def kept_for_good(restic, src, entries):
    """Paths of which an offload keeps the same version as 'entries'."""
    return {p for p, copies in index.held(restic, src).items()
            if any(local.same(entries.get(p), e) for e in copies)}


def report_growth(before, after):
    totals = {}
    for path, e in after.items():
        if path in before or e.type != "file":
            continue
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            top = "/".join(parts[:i])
            if top not in before:
                totals[top] = totals.get(top, 0) + e.size
                break
    big = [(b, p) for p, b in totals.items() if b > BIG]
    if big:
        ui.say("new and large:")
        ui.show([f"{ui.size(b):>10}  {p}" for b, p in sorted(big)[::-1]])


def offload(restic, rel, yes=False, everything=False, drop_skipped=False,
            force=False):
    local.put_back(rel)
    src = index.refresh(restic)
    remote = not_here(restic, src, rel)
    if rel and local.look(rel) is None:
        missing(restic, src, rel, remote)
        return
    local.removable(rel, force)
    note_absent(rel, remote)
    if Options.dry_run:
        preview_offload(restic, rel, everything, drop_skipped, yes)
        return
    snap, complete = restic.backup(rel, "pending", root_tag(rel),
                                   rules=not everything)
    if not complete:
        raise DepotError("some files could not be read; nothing was deleted")
    entries = index.listing(restic, snap)
    absent, changed = local.compare(rel, entries)
    if absent:
        # Only what the rules name may be missing; the rest came too late.
        # restic never stores sockets.
        skipped = set() if everything else set(
            local.outside(rel, restic.would_include(rel)))
        changed += [p for p in absent if p not in skipped
                    and local.kind((HOME / p).lstat()) != "socket"]
    if changed:
        ui.show(changed)
        raise DepotError("these files are new or changed since the upload; "
                         "nothing was deleted, run it again")
    if absent:
        ui.say("not in the backup, because of the exclusion rules:")
        ui.show([f"{ui.size(local.tree_size(HOME / p)):>10}  {p}"
                 for p in absent])
        if not drop_skipped:
            raise DepotError(
                "nothing was deleted; use --everything to upload these too, "
                "or --drop-skipped to delete them without a copy")
        approve_loss(rel, absent)
    files = [e for e in entries.values()
             if e.type != "dir" and within(e.path, rel)]
    total = ui.size(sum(e.size for e in files))
    ui.say(f"~/{rel}: {ui.count(len(files))}, {total}, verified in the backup")
    ui.confirm(CLEAR.format(rel), yes)
    restic.retag(snap, "--remove", "pending", "--add", "offload")
    # Out of reach first, so that nothing can be added while it is checked.
    with config.lock("clearing", "another offload"):
        aside = local.move_aside(rel)
        if local.compare(rel, entries, aside) != (absent, []):
            local.move_back(rel, aside)
            for s in restic.snapshots("offload"):
                if s.key == snap.key:
                    restic.retag(s, "--remove", "offload", "--add", "pending")
            raise DepotError("files changed at the last moment; nothing was "
                             "deleted, run it again")
        index.refresh(restic)
        local.remove(aside)
    ui.say(f"cleared ~/{rel}; to get it back:\n"
           f"    depot pull {shlex.quote(str(HOME / rel))}")


def not_here(restic, src, rel):
    """Files under rel that only the latest backup has: not this laptop, and
    no offload, so the next backup would record them as deleted."""
    if not src.home:
        return []
    entries = index.listing(restic, src.home)
    kept = kept_for_good(restic, src, entries)
    return [e for p, e in entries.items()
            if e.type != "dir" and within(p, rel) and p not in kept
            and local.look(p) is None]


def missing(restic, src, rel, remote):
    """The path to offload is not on this laptop: say what can be done."""
    if not remote and any(within(p, rel) for p in index.held(restic, src)):
        ui.say(f"~/{rel} is already offloaded; nothing to do")
        return
    raise DepotError(
        f"~/{rel} is not on this laptop" + (
            "; to keep its online copy for good:\n    depot offload --remote "
            f"{shlex.quote(str(HOME / rel))}" if remote else
            " and not in the latest backup\n"
            + fetch.deleted_hint(rel.rpartition("/")[2])))


def note_absent(rel, remote):
    """Point out files that only the latest backup has: this offload does not
    keep them, and the next backup records them as deleted."""
    if remote:
        ui.say(f"note: the latest backup also has {ui.count(len(remote))} "
               f"({ui.size(sum(e.size for e in remote))}) of ~/{rel} that this "
               "laptop lacks. This does not keep them for good:")
        ui.show([e.path for e in remote])
        ui.say("to keep them too, first run:\n    depot offload --remote "
               f"{shlex.quote(str(HOME / rel))}")


def approve_loss(rel, paths):
    consent.approve(f"delete files under ~/{rel} that are in no backup",
                    paths)


def preview_offload(restic, rel, everything, drop_skipped, yes):
    home = None if everything else restic.snapshots("home")
    taken = None if everything else restic.would_include(
        rel, home[-1] if home else None)
    size = local.tree_size(HOME / rel)
    skipped = local.outside(rel, taken) if taken is not None else []
    lost = sum(local.tree_size(HOME / p) for p in skipped)
    ui.say(f"~/{rel}: {ui.size(size - lost)} would be uploaded unless already "
           "stored, verified, and then cleared here")
    if skipped:
        ui.say("the exclusion rules skip these, so it would stop and ask for "
               "--everything or --drop-skipped:")
        ui.show([f"{ui.size(local.tree_size(HOME / p)):>10}  {p}"
                 for p in skipped])
        if drop_skipped:
            approve_loss(rel, skipped)
    ui.confirm(CLEAR.format(rel), yes)
    ui.dry("nothing was uploaded or deleted")


def offload_remote(restic, rel):
    """Keep a path that is not here, as in the last backup that has it."""
    src = index.refresh(restic)
    snap = src.home
    if not snap or rel not in index.listing(restic, snap):
        snap = fetch.last_with(restic, rel)
        if "offload" in snap.tags and any(within(rel, r) for r in snap.roots):
            ui.say(f"~/{rel} is already offloaded; nothing to do")
            return
    version = f"~/{rel}, as of {snap.time:%F %H:%M},"
    if ui.dry(f"{version} would be kept remotely for good"):
        return
    # Without the marks of an earlier release, which would delete it in time.
    old = [t for t in snap.tags if t == "released" or t.startswith("on=")]
    restic.retag(snap, "--add", f"offload,{root_tag(rel)}",
                 *(x for t in old for x in ("--remove", t)))
    index.refresh(restic)
    ui.say(f"{version} is now kept remotely for good")


def release(restic, rel):
    src = index.refresh(restic)
    snaps = [s for s in src.offloads if rel in s.roots]
    if not snaps:
        raise DepotError(f"~/{rel} is not offloaded")
    entries = {p: e for s in snaps
               for p, e in index.listing(restic, s).items()
               if e.type != "dir" and within(p, rel)}
    alone = [e for p, e in entries.items()
             if (st := local.look(p)) is None or not local.matches(e, st)]
    if alone:
        ui.say(f"warning: this laptop lacks {ui.count(len(alone))} "
               f"({ui.size(sum(e.size for e in alone))}) of ~/{rel}, or has "
               "another version. What it lacks vanishes from 'find' and 'pull' "
               "at once, and is deleted for good a year from now by 'depot "
               "tidy'. To keep it, first run:\n"
               f"    depot pull {shlex.quote(str(HOME / rel))}")
    consent.approve(f"stop keeping ~/{rel} remotely, so that it is deleted "
                    "a year from now", [f"{ui.count(len(alone))} without "
                                        "a copy on this laptop"]
                    if alone else [])
    if ui.dry(f"~/{rel} would no longer be kept for good"):
        return
    for s in snaps:
        args = ["--remove", root_tag(rel)]
        if len(s.roots) == 1:
            args += ["--remove", "offload"]
            args += [x for t in s.tags if t.startswith("on=")
                     for x in ("--remove", t)]
            args += ["--add", f"released,on={date.today()}"]
        restic.retag(s, *args)
    index.refresh(restic)
    ui.say(f"~/{rel} is no longer kept for good")


def master(restic, yes=False):
    src = index.refresh(restic)
    if not src.home:
        raise DepotError("there is no backup yet, just run 'depot backup'")
    ui.say(f"latest backup: {src.home.time:%F %H:%M} from "
           f"'{src.home.machine}'")
    ui.confirm("Make this laptop the master in its current state?", yes)
    if ui.dry("this laptop would become the master"):
        return
    config.write_state(base=src.home.key, ask=True)
    ui.say("the next backup lists what is missing here and asks first")


def tidy(restic):
    """Apply retention now, whatever the settings keep."""
    cfg, done = restic.cfg, long_released(restic)
    consent.approve("delete backup history for good, except "
                    f"{cfg['keep_daily']} daily, {cfg['keep_weekly']} weekly "
                    f"and {cfg['keep_monthly']} monthly backups",
                    [f"also {ui.count(len(done), 'backup')} of folders "
                     "released over a year ago"] if done else [])
    expire(restic, done, show=True)
    if not ui.dry("nothing was removed; more would be freed than shown, since "
                  "the last step ignores the backups listed above"):
        config.write_state(last_tidy=time.time())


def tidy_if_due(restic):
    """Once a month without asking, so only if the settings keep at least
    what depot does by default: a program could have changed them."""
    last = config.read_state().get("last_tidy")
    if not last:
        config.write_state(last_tidy=time.time())
        return
    if time.time() - last < TIDY * 86400:
        return
    if low := [k for k in ("keep_daily", "keep_weekly", "keep_monthly")
               if restic.cfg[k] < config.DEFAULTS[k]]:
        ui.say(f"warning: old history was not tidied, since {' and '.join(low)}"
               " in config.toml is below depot's default; for that, run "
               "'depot tidy'")
        return
    ui.say("tidying old history, as every month")
    try:
        before = len(restic.snapshots("home"))
        expire(restic, long_released(restic), limits=REWRITE)
        gone = before - len(restic.snapshots("home"))
    except DepotError as e:
        ui.say("warning: old history could not be tidied; the next backup "
               f"tries again. {e}")
        return
    config.write_state(last_tidy=time.time())
    ui.done("old history", f"{ui.count(gone, 'backup')} removed")


def long_released(restic):
    today = datetime.now(timezone.utc).date()
    return [s for s in restic.snapshots("released")
            if today - s.released > timedelta(days=365)]


def expire(restic, done, show=False, limits=()):
    """Offloaded paths are never touched. 'done' goes too."""
    cfg, dry = restic.cfg, ["--dry-run"] if Options.dry_run else []
    now = datetime.now(timezone.utc)
    # A released copy inside a whole backup follows its retention from now.
    for s in done:
        if "home" in s.tags:
            restic.retag(s, "--remove", "released",
                         "--remove", f"on={s.released}")
    restic.run("forget", "--host", HOST, "--tag", "home",
               "--group-by", "host", "--keep-tag", "offload",
               "--keep-tag", "released",
               "--keep-daily", str(cfg["keep_daily"]),
               "--keep-weekly", str(cfg["keep_weekly"]),
               "--keep-monthly", str(cfg["keep_monthly"]), *dry, show=show)
    old = [s.id for s in done if "home" not in s.tags]
    old += [s.id for s in restic.snapshots("pending")
            if now - s.time > timedelta(days=7)]
    if restic.snapshots("home"):
        old += [s.id for s in restic.snapshots("seed")]
    if old:
        restic.run("forget", *old, *dry, show=show)
    restic.run("prune", *limits, *dry, show=show)
