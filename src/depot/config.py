"""Paths, settings and local state."""

import fcntl
import hashlib
import json
import os
import platform
import tomllib
from contextlib import contextmanager
from pathlib import Path

HOME = Path.home()
ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / "rules"


def _xdg(var, default):
    return Path(os.environ.get(var) or HOME / default) / "depot"


CONFIG = _xdg("XDG_CONFIG_HOME", ".config")
STATE = _xdg("XDG_STATE_HOME", ".local/state")
DATA = _xdg("XDG_DATA_HOME", ".local/share")
CACHE = _xdg("XDG_CACHE_HOME", ".cache")

DEFAULTS = {
    "repository": "",
    "machine": platform.node(),
    "limit_upload": 0,
    "sudo": False,
    "unlock_hours": 0,
    "remind_days": 7,
    "seed": [],
    "extra": [],
    "names_only": [],
    "key_expires": "",
    "keep_daily": 7,
    "keep_weekly": 4,
    "keep_monthly": 12,
}


# AI models: large, and can be downloaded again.
NAMES_ONLY = (".local/share/llama.cpp", ".local/share/.u2net", ".EasyOCR",
              ".keras")


class Options:
    """Set once from the command line."""
    dry_run = False
    headless = False
    requests = None     # list to fill while 'batch' previews
    questions = []      # what the preview would have asked
    approved = {}       # what the user has approved: title -> items
    agreed = set()      # questions answered with yes


class DepotError(Exception):
    code = 1


class Usage(DepotError):
    code = 2


class Locked(DepotError):
    code = 4


class NeedsConfirmation(DepotError):
    code = 5


def parse(text, path):
    try:
        return DEFAULTS | tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise DepotError(f"{path} is not valid: {e}") from None


def settings():
    path = CONFIG / "config.toml"
    return parse(path.read_text() if path.exists() else "", path)


def load():
    cfg = settings()
    if not cfg["repository"]:
        raise DepotError("not connected to a backup: run 'depot init'")
    return cfg


def names_only(cfg):
    """Folders that are skipped except for a list of what is in them."""
    return [HOME / os.path.expanduser(p)
            for p in dict.fromkeys([*NAMES_ONLY, *cfg["names_only"]])]


def repository():
    """The address of the backup, or None if not connected."""
    return settings()["repository"] or None


@contextmanager
def lock(name, wait):
    """One depot at a time; says what it waits for."""
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / f"{name}.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"waiting for {wait} to finish", flush=True)
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def credentials(folder=CONFIG):
    path = folder / "credentials"
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text().splitlines()
             if "=" in line and not line.startswith("#"))
    return {k.strip(): v.strip() for k, v in pairs}


def read_state():
    try:
        return json.loads((STATE / "state.json").read_text())
    except (FileNotFoundError, ValueError):     # e.g. cut short by a crash
        return {}


def save(path, data, mode=0o666):
    """Write a file so that a power cut leaves the old or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)     # it may have another mode
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode),
              "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


def laptop(cfg):
    """Identifies this laptop, even if its files are copied to another."""
    try:
        machine = Path("/etc/machine-id").read_bytes()
    except FileNotFoundError:
        machine = b""
    return hashlib.sha256(machine + cfg["machine"].encode()).hexdigest()[:12]


def write_state(**changes):
    state = read_state() | changes
    save(STATE / "state.json", json.dumps(state, indent=4).encode())
