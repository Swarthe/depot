"""Connecting this device to a backup, new or existing, and disconnecting."""

import json
import os
import re
import shlex
import shutil
import sys
from pathlib import Path

from depot import config, consent, host, index, session, ui, vault
from depot.config import CACHE, CONFIG, HOME, ROOT, STATE, DepotError
from depot.restic import HOST, PATIENCE, WRONG, Restic, own_folder

NO_BACKUP = 10      # exit code of restic
OLDEST = (0, 17)
RELEASES = "https://github.com/restic/restic/releases/latest"
PERSONAL = ("exclude.txt", "system.txt", "notes.md")


def init(args):
    ui.say("system:", host.name())
    for text in host.limits():
        ui.say("  not here:", text)
    if not prepare(args.yes, args.no_install):
        return
    text, keys = settings(args)
    if keys is None:
        return
    cfg = config.parse(text, "config.toml")
    address = cfg["repository"]
    exists = probe(cfg, keys)
    ui.say(f"{'found a' if exists else 'no'} backup at {address}")
    if exists and args.new:
        raise DepotError("leave out --new to connect to it")
    if not exists and not args.new:
        if not sys.stdin.isatty():
            raise config.NeedsConfirmation(
                "if the user has no backup yet, repeat with --new; "
                "otherwise the address is wrong")
        ui.confirm("Create a new one there?", False)
    if ui.dry("would ask for its passphrase and connect" if exists else
              "would ask for a new passphrase and create it"):
        return
    restic = connect(cfg, keys) if exists else create(cfg, keys)
    CONFIG.mkdir(parents=True, exist_ok=True)
    CONFIG.chmod(0o700)
    keep_old(text)
    fresh = not (CONFIG / "config.toml").exists() and not args.source
    if exists:
        text = adopt(restic, text, fresh)
    if keys:
        write("credentials", "".join(f"{k}={v}\n" for k, v in keys.items()))
    write("config.toml", text)
    if config.parse(text, "config.toml")["sudo"] and session.saved():
        ui.say("note: the settings want the passphrase behind your login "
               "password; 'depot unlock' moves it there")
    if exists:
        src = index.refresh(restic)
        ui.say("connected" + (f"; latest backup: {src.home.time:%F %H:%M} "
                              f"from '{src.home.machine}'" if src.home else ""))
        ui.say("next: fetch some files, or move to this laptop\n"
               "    depot pull PATH\n"
               "    depot guide new-laptop")
    else:
        ui.say(f"created a backup at {address}\n\n"
               "Save these in your password manager now:\n"
               "  - the passphrase; without it the backup cannot be opened\n"
               + "".join(f"  - {ui.tilde(CONFIG / name)}\n" for name in
                         ("config.toml", *(["credentials"] if keys else [])))
               + "\nnext: depot backup")


def keep_old(text):
    path = CONFIG / "config.toml"
    if path.exists() and (old := path.read_text()) != text:
        write("config.toml.old", old)
        ui.say(f"the previous settings are in {ui.tilde(path)}.old")


def write(name, text):
    config.save(CONFIG / name, text.encode(), 0o600)


def prepare(yes, sparing):
    """Install what is missing. False if a dry run cannot go on."""
    names = [x for x in host.missing() if x == "restic" or not sparing]
    if names:
        command, root = host.installer()
        if not command:
            raise DepotError(f"install first: {' '.join(names)}\n"
                             f"restic is also a single program: {RELEASES}")
        line = shlex.join((["sudo"] if root else []) + command + names)
        if root and not host.password_check():
            raise DepotError(f"run this first: {line}"
                             + ("" if "restic" in names else
                                "\nor go on without it: --no-install"))
        if root:
            consent.approve(f"install {' and '.join(names)}", [line],
                            root=True)
        else:
            ui.confirm(f"Run '{line}'?", yes)
        if ui.dry(f"would run: {line}"):
            return "restic" not in names
        run = ui.sudo if root else ui.run
        run(*command, *names)
        if left := host.missing():
            raise DepotError(
                f"could not install {' and '.join(left)}; try: {line}"
                + ("" if "restic" in left else
                   "\nor go on without it: --no-install"))
    version = Restic(config.DEFAULTS, "none", {}).run("version").stdout
    found = re.search(rb"(\d+)\.(\d+)", version)
    if found and tuple(map(int, found.groups())) < OLDEST:
        raise DepotError(f"restic {found[0].decode()} is too old, depot needs "
                         f"0.17; newer ones: {RELEASES}")
    return True


def settings(args):
    """The text of config.toml and the storage keys, asked for if needed."""
    folder = Path(args.source).expanduser() if args.source else CONFIG
    path = folder / "config.toml"
    if args.source and not path.exists():
        raise DepotError(f"there is no config.toml in {folder}")
    text = (path if path.exists()
            else ROOT / "docs/config.example.toml").read_text()
    known = config.parse(text, path)["repository"]
    if args.source:     # saved on another laptop, perhaps
        text = with_machine(text, config.settings()["machine"])
    current = config.repository()
    address = args.repository or known
    if not address:
        if not sys.stdin.isatty():
            raise DepotError(
                "give --repository ADDRESS, such as s3:https://HOST/BUCKET/"
                "FOLDER or a folder, or --from DIR with the config.toml and "
                "credentials that the user has saved")
        ui.say("Where is the backup, or where should it go? Such as "
               "s3:https://HOST/BUCKET/FOLDER, or a folder.")
        address = input("Address: ").strip()
    if ":" not in address:
        address = os.path.abspath(os.path.expanduser(address))
    if current and address != current:
        raise DepotError(f"this device is connected to {current}\nrun 'depot "
                         "disconnect' first")
    keys = config.credentials(folder)
    if address.startswith("s3:") and "AWS_ACCESS_KEY_ID" not in keys:
        if ui.dry("would ask for the storage key and look for a backup at "
                  + address):
            return text, None
        keys = ask_keys(address, args.key_id)
    return with_address(text, address), keys


def with_address(text, address):
    line = f"repository = {json.dumps(address, ensure_ascii=False)}"
    text, count = re.subn(r"(?m)^repository\s*=.*$", lambda m: line, text)
    return text if count else f"{line}\n{text}"


def with_machine(text, name):
    """Settings under this laptop's own name, set only if unlike the host."""
    text = re.sub(r"(?m)^machine\s*=.*\n?", "", text)
    if name == config.DEFAULTS["machine"]:
        return text
    return f"machine = {json.dumps(name, ensure_ascii=False)}\n{text}"


def region(address):
    found = re.search(r"//s3[.-]([a-z]+-[a-z0-9-]+)\.", address)
    return found[1] if found else None


def ask_keys(address, key_id):
    if not key_id:
        key_id = (input("ID of the storage key: ") if sys.stdin.isatty()
                  and not config.Options.headless
                  else ui.secret("ID of the storage key"))
    keys = {"AWS_ACCESS_KEY_ID": key_id.strip(),
            "AWS_SECRET_ACCESS_KEY":
                ui.secret("Secret part of the storage key").strip()}
    if place := region(address):
        keys["AWS_DEFAULT_REGION"] = place
    return keys


def probe(cfg, keys):
    """Whether there is a repository. No passphrase is needed for that."""
    out = Restic(cfg, "only a probe", keys).run(
        "cat", "config", ok=(0, NO_BACKUP, WRONG), timeout=PATIENCE)
    return out.returncode != NO_BACKUP


def connect(cfg, keys):
    if session.unlocked() or (
            cfg["sudo"] and vault.FILE.exists()):
        restic = Restic(cfg, None, keys)
        if not restic.run("cat", "config", ok=(0, WRONG)).returncode:
            return restic
    word = ui.secret("Backup passphrase")
    restic = Restic(cfg, word, keys)
    if restic.run("cat", "config", ok=(0, WRONG)).returncode:
        raise config.Locked("wrong passphrase; nothing was changed")
    remember(word, cfg)
    return restic


def remember(word, cfg):
    """Not being able to is no reason to stop halfway."""
    try:
        session.store(word, cfg["unlock_hours"], cfg["sudo"])
    except DepotError as e:
        ui.say(f"warning: the passphrase was not stored: {e}\n"
               "run 'depot unlock' later")


def create(cfg, keys):
    if own_folder(cfg["repository"]):
        ui.say("warning: this is inside your home folder, so it is lost along "
               "with the files; it is left out of the backup itself")
    word = ui.secret("New backup passphrase")
    if len(word) < 16:
        ui.say("warning: this passphrase protects everything, and one under "
               "16 characters may be guessed")
    if ui.secret("Repeat the new passphrase") != word:
        raise DepotError("the passphrases differ")
    restic = Restic(cfg, word, keys)
    restic.run("init")
    remember(word, cfg)
    return restic


def adopt(restic, text, fresh):
    """Take over personal rules and settings from the latest backup."""
    if not CONFIG.is_relative_to(HOME) or not restic.snapshots("home"):
        return text

    def saved(name):
        out = restic.run("dump", "--host", HOST, "--tag", "home", "latest",
                         f"/.config/depot/{name}", ok=(0, 1))
        return None if out.returncode else out.stdout.decode()

    for name in PERSONAL:
        if not (CONFIG / name).exists() and (old := saved(name)) is not None:
            write(name, old)
            ui.say(f"took over {name} from the backup")
    old = saved("config.toml") if fresh else None
    if old is None:
        return text
    ui.say("took over the settings from the backup, except the laptop's name")
    return with_address(with_machine(old, config.DEFAULTS["machine"]),
                        config.parse(text, "config.toml")["repository"])


def disconnect(yes):
    address = config.repository()
    if not address:
        ui.say("not connected")
        return
    ui.say("The backup, your files and your settings stay. The passphrase, "
           "the storage key and the local index are removed from this device.")
    ui.confirm(f"Disconnect from {address}? Have the storage key saved "
               "elsewhere if you need it again.", yes)
    if ui.dry("nothing was removed"):
        return
    if config.settings()["sudo"]:
        vault.remove()
    session.lock()
    write("config.toml", with_address(
        (CONFIG / "config.toml").read_text(), ""))
    (CONFIG / "credentials").unlink(missing_ok=True)
    (STATE / "state.json").unlink(missing_ok=True)
    shutil.rmtree(CACHE, ignore_errors=True)
    ui.say("disconnected; 'depot init' connects again")
