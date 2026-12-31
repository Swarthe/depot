"""Paths, settings and local state."""

import hashlib
import json
import os
import platform
import tomllib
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
    "unlock_hours": 4,
    "remind_days": 3,
    "seed": [],
    "extra": [],
    "models": [".local/share/llama.cpp"],
    "key_expires": "",
    "keep_daily": 7,
    "keep_weekly": 4,
    "keep_monthly": 12,
}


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


class Locked(DepotError):
    code = 4


class NeedsConfirmation(DepotError):
    code = 5


def load():
    path = CONFIG / "config.toml"
    cfg = DEFAULTS | (tomllib.loads(path.read_text()) if path.exists()
                      else {})
    if not cfg["repository"]:
        raise DepotError("not connected to a backup: run 'depot init'")
    return cfg


def repository():
    """The address of the backup, or None if not connected."""
    try:
        return load()["repository"]
    except DepotError:
        return None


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


def save(path, data):
    """Write a file so that a power cut leaves the old or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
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
