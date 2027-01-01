"""The backup passphrase: saved on this device, for the user or for root to
read, or kept for some hours in the kernel keyring, which forgets it by itself.

If none of these is possible, each command asks once.
"""

import os
import subprocess

from depot import config, host, ui, vault
from depot.config import DepotError, Locked

NAME = "depot"
SAVED = config.CONFIG / "passphrase"
_typed = None       # for systems without a keyring


def _keyctl(*args, data=None):
    try:
        return subprocess.run(["keyctl", *args], input=data,
                              capture_output=True)
    except FileNotFoundError:
        raise DepotError("keyctl is missing; install keyutils") from None


def _find():
    out = _keyctl("search", "@u", "user", NAME)
    return out.stdout.decode().strip() if out.returncode == 0 else None


def store(passphrase, hours, sudo=False):
    """Keep it for so many hours, or with 0 until lock(); or behind the login
    password for good, and open for so many hours."""
    if sudo:
        vault.write(passphrase)
        cache(passphrase, hours)
    elif hours:
        cache(passphrase, hours)
    else:
        lock()
        config.save(SAVED, passphrase.encode(), 0o600)


def cache(passphrase, hours):
    """Keep it in memory only; with 0 hours, for this command."""
    global _typed
    lock()
    if not hours or not host.keyring():
        _typed = passphrase
        return
    # A key added straight to @u is not always possessed by this session,
    # so set it up in @s first and then link it.
    out = _keyctl("padd", "user", NAME, "@s", data=passphrase.encode())
    if out.returncode:
        raise DepotError("keyctl: " + out.stderr.decode().strip())
    key = out.stdout.decode().strip()
    for args in (("setperm", key, "0x3f3f0000"),
                 ("timeout", key, str(int(hours * 3600))),
                 ("link", key, "@u"),
                 ("unlink", key, "@s")):
        out = _keyctl(*args)
        if out.returncode:
            _keyctl("revoke", key)
            raise DepotError("keyctl: " + out.stderr.decode().strip())


def lock():
    """Forget it, except in root's file. Returns whether it was anywhere."""
    had = SAVED.exists()
    SAVED.unlink(missing_ok=True)
    key = _find() if host.keyring() else None
    if key:
        _keyctl("revoke", key)
        _keyctl("unlink", key, "@u")
    return had or bool(key)


def saved():
    return SAVED.read_text().rstrip("\n") if SAVED.exists() else None


def _provided():
    return any(os.environ.get(x)
               for x in ("RESTIC_PASSWORD", "RESTIC_PASSWORD_FILE"))


def _kept():
    if (word := saved()) is not None:
        return word
    if _typed is not None or not host.keyring():
        return _typed
    key = _find()
    out = _keyctl("pipe", key) if key else None
    return None if not out or out.returncode else out.stdout.decode()


def passphrase(ask=True):
    """The passphrase, or None if restic's own variables provide it."""
    global _typed
    if _provided():
        return None
    word = _kept()
    cfg = config.settings()
    if ask and word is None and cfg["sudo"] and vault.FILE.exists():
        word = opened(cfg["unlock_hours"])
    if ask and word is None and not host.keyring():
        word = _typed = ui.secret("Backup passphrase")
    if word is None:
        raise Locked("locked: run 'depot unlock'")
    return word


def opened(hours):
    """The passphrase from root's file, for the login password."""
    word = vault.read()
    cache(word, hours)
    return word


def unlocked():
    return _provided() or _kept() is not None
