import argparse
import json
import re
import shlex
import sys
import textwrap

from depot import (apply, batch, browse, config, consent, fetch, host, local,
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
    if args.to and not (args.at or args.old):
        raise Usage("--to needs --at or --old")
    if bool(args.at) + args.old + args.delete > 1:
        raise Usage("use only one of --at, --old and --delete")
    restic, rel = connect(), local.relative(args.path or HOME)
    if args.old:
        if not rel:
            raise Usage("--old needs a path inside home")
        fetch.pull_old(restic, rel, args.to)
    elif args.at:
        fetch.pull_dated(restic, rel, args.at, args.to)
    elif args.delete:
        fetch.pull_exact(restic, rel, args.with_offloaded, args.yes)
    else:
        fetch.pull(restic, rel, args.with_offloaded, args.yes)


def cmd_master(args):
    ops.master(connect(), args.yes)


def cmd_tidy(args):
    ops.tidy(connect())


def cmd_check(args):
    extra = [f"--read-data-subset={args.read}"] if args.read else []
    restic = connect()
    restic.snapshots("home")    # soon tells if the storage does not answer
    restic.run("check", *extra, show=True)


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


def parser():
    p = argparse.ArgumentParser(
        prog="depot", usage="depot [-h] COMMAND ...",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="AI agents: run 'depot guide' first. Exit codes: 0 done, "
               "1 failed,\n2 wrong usage, 3 some files unreadable, 4 locked "
               "or not approved,\n5 needs --yes")
    listed = ["Encrypted remote copy of the home folder"]
    sub = p.add_subparsers(dest="command", metavar="COMMAND", prog="depot",
                           help=argparse.SUPPRESS)

    def group(title):
        listed.append(f"\n{title}:")

    def add(name, func, text, *flags):
        listed.append(textwrap.fill(text, 79, initial_indent=f"  {name:<12}",
                                    subsequent_indent=" " * 14))
        s = sub.add_parser(name, description=text)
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

    group("Everyday")
    add("backup", cmd_backup, "save the home folder, deletions included", yes)
    s = add("pull", cmd_pull, "fetch a path from the backup", yes,
            ("--delete", "match the latest backup exactly"),
            ("--with-offloaded", "also fetch offloaded folders below it"),
            ("--old", "version in the last backup that has it, such as of a "
             "deleted file, put into ~/restored"))
    s.add_argument("path", nargs="?", help=f"{place}; default: all of home")
    s.add_argument("--at", metavar="YYYY-MM-DD", help="version in the last "
                   "backup up to this day, put into ~/restored")
    s.add_argument("--to", metavar="DIR", help="target folder for --at "
                   "and --old")
    s = add("offload", cmd_offload, "clear a path here but keep it "
            "remotely for good", yes,
            ("--everything", "upload files the rules would skip too"),
            ("--drop-skipped", "delete skipped files without a copy"),
            ("--remote", "keep a path that is not on this laptop but in a "
             "backup; nothing is uploaded or deleted"),
            ("--force", "allow settings folders and depot itself"))
    s.add_argument("path", help=place)
    s = add("find", browse.find, "search names, offline too", as_json,
            ("--remote", "only what is not on this laptop"),
            ("--all", "also list what is inside matching folders"),
            ("--old", "deleted files instead: in older backups only"))
    s.add_argument("words", nargs="+")
    s.add_argument("--limit", type=int, default=100)
    s = add("ls", browse.ls, "list a folder as backed up", as_json)
    s.add_argument("path", nargs="?", help=place)
    s.add_argument("--limit", type=int, default=200)
    add("status", browse.status, "show the last backup, offloaded folders and "
        "warnings", as_json,
        ("--skipped", "also list large items that the rules skip or "
         "that are new"))

    group("Occasional")
    s = add("release", cmd_release, "stop keeping an offloaded path")
    s.add_argument("path", help=place)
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
    add("master", cmd_master, "make this laptop, as it is now, the one that "
        "backs up, in place of the one that made the latest backup", yes)
    add("tidy", cmd_tidy, "delete old history now; 'backup' does it every "
        "month")
    s = add("check", cmd_check, "verify the backup")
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

    group("For agents and scripts")
    s = add("batch", cmd_batch, "preview several commands, ask once for all "
            "of them, then run them in order", yes)
    s.add_argument("commands", nargs="*", metavar="'COMMAND ARG...'",
                   help="one quoted argument each; lines from stdin if none")
    s = add("guide", cmd_guide, "instructions for AI agents; read this first")
    s.add_argument("topic", nargs="?", help="new-laptop or recovery")
    add("due", browse.due, "short text for a status bar if the last backup is "
        "older than remind_days or the storage key expires; else nothing")
    s = add("restic", cmd_restic, "run restic with depot's settings")
    s.add_argument("args", nargs=argparse.REMAINDER)
    p.description = "\n".join(listed)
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
