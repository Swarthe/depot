import argparse
import json
import re
import shlex
import sys
import time
from datetime import date

from depot import (apply, batch, config, consent, fetch, host, index, local,
                   ops, plan, session, setup, system, ui, vault)
from depot.config import HOME, DepotError, Locked, Options, Usage
from depot.restic import HARMLESS, PATIENCE, WRONG, Restic


def connect():
    return Restic(config.load())


def cmd_init(args):
    setup.init(args)


def cmd_disconnect(args):
    setup.disconnect(args.yes)


def cmd_unlock(args):
    cfg = config.load()
    hours = cfg["unlock_hours"] if args.hours is None else args.hours
    if ui.dry("the passphrase would be checked and "
              + ("kept behind your login password" if cfg["sudo"] else
                 f"kept for {hours:g} hours" if hours else "saved")):
        return
    if hours and not cfg["sudo"] and not host.keyring():
        ui.say("the passphrase cannot be kept for some hours on this system; "
               "'--hours 0' saves it")
        return
    if cfg["sudo"] and vault.FILE.exists():
        if fits(cfg, session.opened(hours)):
            ui.say(f"unlocked for {hours:g} hours" if hours else
                   "your login password opens the backup, each time")
            return
        ui.say("note: the passphrase of the backup has changed")
    # Saved before 'sudo' was turned on, so there is no need to type it.
    word = session.saved() if cfg["sudo"] else None
    if not word or not fits(cfg, word):
        word = ui.secret("Backup passphrase")
        if not fits(cfg, word):
            raise Locked("wrong passphrase; nothing was changed")
    session.store(word, hours, cfg["sudo"])
    if cfg["sudo"]:
        ui.say("only root can read the passphrase now; your login password "
               "opens it" + (f" for {hours:g} hours" if hours else ""))
        return
    if vault.FILE.exists():
        ui.say(f"note: no longer used, delete it: sudo rm {vault.FILE}")
    ui.say(f"unlocked for {hours:g} hours" if hours else "unlocked until "
           f"'depot lock'; saved in {ui.tilde(session.SAVED)}")


def fits(cfg, word):
    return not Restic(cfg, word).run("cat", "config", ok=(0, WRONG),
                                     timeout=PATIENCE).returncode


def cmd_lock(args):
    if ui.dry("the passphrase would be forgotten on this device"):
        return
    print("locked" if session.lock() else "was already locked")


def cmd_backup(args):
    return 0 if ops.backup(connect(), args.yes) else 3


def cmd_offload(args):
    rel = local.relative(args.path)
    if args.remote:
        ops.offload_remote(connect(), rel)
    else:
        ops.offload(connect(), rel, args.yes, args.everything,
                    args.drop_skipped, args.force)


def cmd_release(args):
    ops.release(connect(), local.relative(args.path))


def cmd_pull(args):
    if args.to and not args.at:
        raise Usage("--to needs --at")
    if args.at and args.delete:
        raise Usage("--delete cannot be combined with --at")
    restic, rel = connect(), local.relative(args.path or HOME)
    if args.at:
        fetch.pull_dated(restic, rel, args.at, args.to)
    elif args.delete:
        fetch.pull_exact(restic, rel, args.with_offloaded, args.yes)
    else:
        fetch.pull(restic, rel, args.with_offloaded, args.yes)


def cmd_refresh(args):
    index.refresh(connect())
    ui.say("index updated")


def entries():
    """Merged index; works offline and locked once cached."""
    return index.merged(None, index.cached())


def row(e):
    where = "remote" if local.look(e.path) is None else "local"
    return {"path": e.path, "type": e.type, "size": e.size,
            "modified": time.strftime("%F", time.localtime(e.mtime / 1e9)),
            "where": where}


def emit(found, known, args):
    more, found = len(found) - args.limit, found[:args.limit]
    # Folders that are here, but not with all their files.
    partly = set() if all(e.type != "dir" for e in found) else (
        local.folders_of(p for p in known if local.look(p) is None))
    rows = [row(e) for e in found]
    for r in rows:
        if r["where"] == "local" and r["path"] in partly:
            r["where"] = "partly"
    if more > 0:
        print(f"{more} more; raise --limit", file=sys.stderr)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
        return
    for r in rows:
        mark = "/" if r["type"] == "dir" else ""
        amount = "" if mark and not r["size"] else ui.size(r["size"])
        where = f"{r['where']:<7}"
        if r["where"] != "local":
            where = ui.paint(where, ui.YELLOW if mark else ui.CYAN)
        name = f"~/{r['path']}{mark}"
        name = ui.paint(name, ui.BOLD) if mark else name
        print(f"{where}{amount:>10}  {r['modified']}  {name}")


def cmd_find(args):
    words = [w.lower() for w in args.words]

    def hit(path):
        return all(w in path.lower() for w in words)

    known = entries()
    matching = sorted(filter(hit, known))
    hits = {p: known[p] for p in matching
            if not (args.remote and local.look(p))}
    if not hits:
        ui.say("everything that matches is on this laptop" if matching else
               "nothing in the latest backup or in offloaded folders; "
               + fetch.deleted_hint(args.words[0]), stream=sys.stderr)
    # A folder that is listed stands for everything in it.
    found = [e for p, e in hits.items()
             if args.all or p.rpartition("/")[0] not in hits]
    emit(found, known, args)


def cmd_ls(args):
    rel = local.relative(args.path or HOME)
    prefix = rel + "/" if rel else ""
    known, sizes = entries(), {}
    for path, e in known.items():
        if path.startswith(prefix) and path != rel:
            top = prefix + path[len(prefix):].partition("/")[0]
            sizes[top] = sizes.get(top, 0) + (e.size if e.type != "dir" else 0)
    # A folder that only an offload knows has no entry of its own.
    found = [known[p]._replace(size=sizes[p]) if p in known else index.Entry(
                 p, "dir", sizes[p], max(e.mtime for q, e in known.items()
                                         if q.startswith(p + "/")), 0o700)
             for p in sorted(sizes)]
    if rel in known and known[rel].type != "dir":
        found = [known[rel]]
    if not found:
        raise DepotError(f"nothing in the backup under ~/{rel}")
    emit(found, known, args)


def key_warning(cfg):
    if not cfg["key_expires"]:
        return None
    try:
        last = date.fromisoformat(str(cfg["key_expires"]))
    except ValueError:
        return "key_expires is not a date like 2027-12-31"
    days = (last - date.today()).days
    if days > 30:
        return None
    return (f"storage key expires in {days} days" if days >= 0
            else "storage key has expired")


def cmd_status(args):
    state, warning = config.read_state(), key_warning(config.load())
    last = state.get("last_backup")
    info = {"unlocked": session.unlocked(),
            "days_since_backup":
                round((time.time() - last) / 86400, 1) if last else None,
            "master": None, "latest_backup": None, "latest_from": None,
            "offloaded": [], "warnings": [warning] if warning else []}
    try:
        src = index.cached()
    except DepotError as e:
        src = None
        info["warnings"].append(str(e))
    if src and src.home:
        info |= {"master": state.get("base") == src.home.key,
                 "latest_backup": f"{src.home.time:%F %H:%M}",
                 "latest_from": src.home.machine,
                 "offloaded": index.offloaded(src)}
    info["warnings"] += [f"{ui.size(b)} in {p}, delete it when not needed"
                         for p, b in local.leftovers().items()]
    for rel, aside in local.interrupted():
        info["warnings"].append(
            f"an offload of ~/{rel} is running or was interrupted; "
            f"{aside} may hold files that are in no backup. "
            + ("Compare the two before deleting it"
               if local.look(rel) else "Repeat the offload to put it back"))
    if config.settings()["sudo"] and session.saved():
        info["warnings"].append("the passphrase is still in a plain file; "
                                "'depot unlock' puts it behind your login "
                                "password")
    if state.get("incomplete"):
        info["warnings"].append("the last backup left out files that it could "
                                "not read; 'depot backup' lists them")
    left_out = (skipped(src, state) if args.skipped and src and src.home
                else None)
    if args.json:
        if args.skipped:
            info["skipped"] = left_out
        print(json.dumps(info, ensure_ascii=False))
        return
    info["offloaded"] = [
        f"~/{x['path']} (" + (f"{x['missing']} of {ui.count(x['files'])} only "
                              "remote)" if x["missing"] else "also here)")
        for x in info["offloaded"]]
    for key, value in info.items():
        if not isinstance(value, list):
            value = [value if isinstance(value, float) else
                     {True: "yes", False: "no", None: "none yet"}.get(
                         value, value)]
        elif key == "warnings":
            value = [ui.paint(x, ui.YELLOW) for x in value]
        label = ui.paint(f"{key.replace('_', ' ') + ':':<19}", ui.BOLD)
        # One item per line, below each other.
        print(label + f"\n{'':19}".join(map(str, value or ["none"])))
    if left_out is not None:
        ui.say("largest items not in the latest backup:")
        ui.show([f"{ui.size(x['size']):>10}  {'NEW ' if x['new'] else ''}"
                 f"{x['path']}" for x in left_out] or ["none over 50 MB"], 40)


def skipped(src, state):
    """Largest local folders that the latest backup does not contain."""
    held = index.listing(None, src.home)
    absent, _ = local.compare("", held)
    sizes = sorted(((local.tree_size(HOME / p), p) for p in absent),
                   reverse=True)
    known = set(state.get("skipped", []))
    big = [(b, p) for b, p in sizes if b > 50 * 10**6]
    if not Options.dry_run:
        config.write_state(skipped=[p for _, p in big])
    return [{"path": p, "size": b, "new": p not in known} for b, p in big]


def cmd_master(args):
    ops.master(connect(), args.yes)


def cmd_tidy(args):
    ops.tidy(connect())


def cmd_check(args):
    extra = [f"--read-data-subset={args.read}"] if args.read else []
    connect().run("check", *extra, show=True)


def cmd_system(args):
    if not host.arch():
        raise DepotError("'depot system' works on Arch Linux only; this is "
                         f"{host.name()}, nothing was changed")
    machine = config.load()["machine"]
    if args.action == "ignore":
        if not args.items:
            raise DepotError("give a path or package:NAME to ignore")
        for item in args.items:
            apply.ignore(item)
        return
    if args.action == "save":
        if ui.dry(f"would record in {system.BASE / machine}"):
            return
        system.capture(machine)
        print("recorded in", system.BASE / machine)
        return
    source = args.source or system.recorded(machine)
    extra = config.load()["extra"]
    if not args.json:
        ui.say("compared with the record of", source)
    if args.action == "apply":
        apply.apply(source, machine, args.items, extra, args.upgrade,
                    args.yes)
        return
    only = plan.targets(args.items)
    if source == machine:
        found = plan.make_plan(source, None, only)
    else:
        with system.current() as here:
            found = plan.make_plan(source, here, only, extra)
    if args.json:
        data = plan.as_json(found) | {"record": str(system.BASE / source)}
        print(json.dumps(data, ensure_ascii=False))
    else:
        plan.show(found, system.BASE / source)


def cmd_restic(args):
    if args.args[:1] == ["--"]:     # needed before options of restic
        del args.args[0]
    if "--headless" in args.args:   # restic has no such option
        args.args.remove("--headless")
        Options.headless = True
    command = "restic " + shlex.join(args.args)
    # Short options can be combined, such as -qt.
    writes = any(re.match("--target|-[a-zA-Z]*t", a) for a in args.args)
    secret = args.args[:1] == ["cat"] and {"key", "masterkey"} & {*args.args}
    if args.args and (args.args[0] not in HARMLESS or writes or secret):
        consent.approve(f"run directly: {command}",
                        ["prints a key of the backup"] if secret else [])
    if ui.dry(f"would run {command}"):
        return 0
    return connect().run(*args.args, show=True, ok=range(256)).returncode


def cmd_guide(args):
    if not args.topic:
        text = (config.ROOT / "contrib/skill/SKILL.md").read_text()
        print(text.split("---\n", 2)[2].strip())
        return
    topics = {p.stem: p for p in (config.ROOT / "docs").glob("*.md")}
    if args.topic not in topics:
        raise DepotError("topics: " + ", ".join(sorted(topics)))
    print(topics[args.topic].read_text().strip())
    own = config.CONFIG / "notes.md"
    if own.exists():
        print(f"\n# The user's own notes ({own})\n\n"
              + own.read_text().strip())


def cmd_batch(args):
    return batch.run(args.commands or sys.stdin.read().splitlines(),
                     parser(), args.yes)


def cmd_due(args):
    if not config.repository():
        return
    cfg, last = config.load(), config.read_state().get("last_backup")
    days = (time.time() - last) / 86400 if last else None
    texts = [key_warning(cfg)]
    if cfg["remind_days"] and (days is None or days > cfg["remind_days"]):
        texts.insert(0, f"{days:.0f} days" if last else "no backup")
    if any(texts):
        print(", ".join(filter(None, texts)))


def parser():
    p = argparse.ArgumentParser(
        prog="depot",
        description="Encrypted remote copy of the home folder",
        epilog="AI agents: run 'depot guide' first. Exit codes: 0 done, "
               "1 failed, 2 wrong usage, 3 some files unreadable, 4 locked "
               "or not approved, 5 needs --yes")
    sub = p.add_subparsers(dest="command", metavar="COMMAND")

    def add(name, func, text, *flags):
        s = sub.add_parser(name, help=text, description=text)
        s.add_argument("-n", "--dry-run", action="store_true",
                       help="show what would happen, change nothing")
        s.add_argument("--headless", action="store_true",
                       help="ask for passwords in a window")
        s.set_defaults(func=func)
        for flag, about in flags:
            s.add_argument(flag, action="store_true", help=about)
        return s

    place = "from the current folder, or ~/..."
    yes = ("--yes", "confirm without asking")
    as_json = ("--json", "machine-readable output")
    s = add("init", cmd_init, "connect to a backup, or create one; installs "
            "restic if it is missing", yes,
            ("--new", "create a backup, there is none yet"),
            ("--no-install", "go on without optional programs"))
    s.add_argument("--repository", metavar="ADDRESS",
                   help="a folder or s3:https://HOST/BUCKET/FOLDER")
    s.add_argument("--from", dest="source", metavar="DIR",
                   help="folder with a saved config.toml and credentials")
    s.add_argument("--key-id", help="ID of the storage key; the secret part "
                   "is asked for")
    add("disconnect", cmd_disconnect, "forget the backup and its keys on this "
        "device; the backup stays", yes)
    s = add("unlock", cmd_unlock, "save the passphrase on this device")
    s.add_argument("--hours", type=float, help="keep it in memory only, for "
                   "so long; 0 saves it. Default: unlock_hours")
    add("lock", cmd_lock, "forget the passphrase on this device")
    add("backup", cmd_backup, "save the home folder, deletions included", yes)
    s = add("pull", cmd_pull, "fetch a path from the backup", yes,
            ("--delete", "match the latest backup exactly"),
            ("--with-offloaded", "also fetch offloaded folders below it"))
    s.add_argument("path", nargs="?", help=f"{place}; default: all of home")
    s.add_argument("--at", metavar="YYYY-MM-DD", help="version in the last "
                   "backup up to this day, put into ~/restored")
    s.add_argument("--to", metavar="DIR", help="target folder for --at")
    s = add("offload", cmd_offload, "clear a path but keep it remotely", yes,
            ("--everything", "upload files the rules would skip too"),
            ("--drop-skipped", "delete skipped files without a copy"),
            ("--remote", "keep a path that is only in the latest backup"),
            ("--force", "allow settings folders and depot itself"))
    s.add_argument("path", help=place)
    s = add("release", cmd_release, "stop keeping an offloaded path")
    s.add_argument("path", help=place)
    s = add("find", cmd_find, "search names, offline too", as_json,
            ("--remote", "only what is not on this laptop"),
            ("--all", "also list what is inside matching folders"))
    s.add_argument("words", nargs="+")
    s.add_argument("--limit", type=int, default=100)
    s = add("ls", cmd_ls, "list a folder as backed up", as_json)
    s.add_argument("path", nargs="?", help=place)
    s.add_argument("--limit", type=int, default=200)
    add("status", cmd_status, "show backup state as last seen; 'depot "
        "refresh' updates it", as_json,
        ("--skipped", "also list large items not backed up"))
    add("refresh", cmd_refresh, "update the local index")
    add("master", cmd_master, "make this laptop the master", yes)
    add("tidy", cmd_tidy, "expire old history")
    s = add("check", cmd_check, "verify the repository")
    s.add_argument("--read", metavar="5%", help="share of data to download")
    s = add("system", cmd_system, "record, compare or apply system changes",
            yes, as_json,
            ("--upgrade", "upgrade the whole system during apply"))
    s.add_argument("action", choices=["save", "diff", "apply", "ignore"])
    s.add_argument("items", nargs="*", metavar="ITEM",
                   help="path, package, 'shell' or 'groups'; * is a "
                        "wildcard. Named items are applied whatever their "
                        "class.")
    s.add_argument("--from", dest="source", metavar="MACHINE")
    s = add("restic", cmd_restic, "run restic with depot's settings")
    s.add_argument("args", nargs=argparse.REMAINDER)
    s = add("batch", cmd_batch, "preview several commands, ask once for all "
            "of them, then run them in order", yes)
    s.add_argument("commands", nargs="*", metavar="'COMMAND ARG...'",
                   help="one quoted argument each; lines from stdin if none")
    s = add("guide", cmd_guide, "instructions for AI agents; read this first")
    s.add_argument("topic", nargs="?", help="new-laptop or recovery")
    add("due", cmd_due, "short text for a status bar if the last backup is "
        "older than remind_days or the storage key expires; else nothing")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if not args.command:
        parser().print_help()
        return Usage.code
    # File names need not be valid UTF-8.
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
    Options.dry_run = getattr(args, "dry_run", False)
    Options.headless = getattr(args, "headless", False)
    if Options.headless and args.command in (
            "init", "system", "batch"):
        code = consent.private_terminal()
        if code is not None:
            return code
    try:
        return args.func(args) or 0
    except DepotError as e:
        sys.stdout.flush()      # what it refers to comes first
        ui.say("depot:", e, stream=sys.stderr)
        return e.code
    except OSError as e:
        ui.say("depot:", e, stream=sys.stderr)
        return 1
    except KeyboardInterrupt:
        again = args.command in ("backup", "offload", "pull")
        ui.say("\ndepot: interrupted" + ("; repeat it to continue" if again
                                         else ""), stream=sys.stderr)
        return 130
