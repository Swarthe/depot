"""The backup passphrase: saved on this device, or kept for some hours in the
kernel keyring, which forgets it by itself.

If neither is possible, each command asks once.
"""

import os
import subprocess

from depot import config, host, ui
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


def store(passphrase, hours):
    """Keep it for so many hours, or with 0 until lock()."""
    global _typed
    lock()
    if not hours:
        config.save(SAVED, passphrase.encode(), 0o600)
        return
    if not host.keyring():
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
    """Forget it, wherever it is. Returns whether it was anywhere."""
    saved = SAVED.exists()
    SAVED.unlink(missing_ok=True)
    key = _find() if host.keyring() else None
    if key:
        _keyctl("revoke", key)
        _keyctl("unlink", key, "@u")
    return saved or bool(key)


def _provided():
    return any(os.environ.get(x)
               for x in ("RESTIC_PASSWORD", "RESTIC_PASSWORD_FILE"))


def _kept():
    if SAVED.exists():
        return SAVED.read_text().rstrip("\n")
    if not host.keyring():
        return _typed
    key = _find()
    out = _keyctl("pipe", key) if key else None
    return None if not out or out.returncode else out.stdout.decode()


def passphrase():
    """The passphrase, or None if restic's own variables provide it."""
    global _typed
    if _provided():
        return None
    word = _kept()
    if word is None and not host.keyring():
        word = _typed = ui.secret("Backup passphrase")
    if word is None:
        raise Locked("locked: run 'depot unlock'")
    return word


def unlocked():
    return _provided() or _kept() is not None
