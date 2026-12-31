"""The passphrase in a file that only root can read, so that opening the backup
takes the login password. The file itself is not encrypted."""

import os
import subprocess
from pathlib import Path

from depot import consent, ui
from depot.config import DepotError

# Outside home, where nothing but root can swap it for a link to another file,
# and outside /etc, which is recorded for the backup.
FOLDER = Path("/var/lib/depot")
FILE = FOLDER / f"passphrase-{os.getuid()}"
OPEN = "Login password to open the backup"
LOCK = "Login password, which will open the backup from now on"


def _sudo(*cmd, **kwargs):
    out = ui.sudo(*cmd, **kwargs)
    if out.returncode:
        raise DepotError(f"'sudo {' '.join(map(str, cmd))}' did not work")
    return out.stdout


def write(passphrase):
    with consent.root(LOCK):
        _sudo("install", "-d", "-m", "755", FOLDER)
        _sudo("install", "-m", "600", "/dev/stdin", FILE,
              input=passphrase.encode())


def read():
    with consent.root(OPEN):
        return _sudo("cat", FILE, stdout=subprocess.PIPE).decode()


def remove():
    if FILE.exists():
        with consent.root("Login password to remove the passphrase"):
            _sudo("rm", FILE)
