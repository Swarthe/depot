"""Passphrase cache in the kernel keyring, which expires by itself.

Without a keyring, each command asks once.
"""

import os
import subprocess

from depot import host, ui
from depot.config import DepotError, Locked

NAME = "depot"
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


def store(passphrase, hours):
    global _typed
    if not host.keyring():
        _typed = passphrase
        return
    lock()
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
    key = _find()
    if key:
        _keyctl("revoke", key)
        _keyctl("unlink", key, "@u")
    return bool(key)


def _provided():
    return any(os.environ.get(x)
               for x in ("RESTIC_PASSWORD", "RESTIC_PASSWORD_FILE"))


def passphrase():
    """The cached passphrase, or None if restic's own variables provide it."""
    global _typed
    if _provided():
        return None
    if not host.keyring():
        _typed = _typed or ui.secret("Backup passphrase")
        return _typed
    key = _find()
    out = _keyctl("pipe", key) if key else None
    if not out or out.returncode:
        raise Locked("locked: run 'depot unlock'")
    return out.stdout.decode()


def unlocked():
    if not host.keyring():
        return _provided() or _typed is not None
    try:
        passphrase()
    except DepotError:
        return False
    return True
