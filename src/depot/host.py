"""What this system is, and which parts of depot work on it."""

import os
import platform
import shutil
import subprocess
from functools import cache
from pathlib import Path

from depot import config

PACMAN = Path("/var/lib/pacman/local")


def termux():
    return "com.termux" in os.environ.get("PREFIX", "")


def arch():
    return bool(shutil.which("pacman")) and PACMAN.is_dir()


def name():
    if termux():
        return "Android (Termux)"
    if platform.system() == "Darwin":
        return f"macOS {platform.mac_ver()[0]}"
    try:
        return platform.freedesktop_os_release()["PRETTY_NAME"]
    except (OSError, KeyError):
        return platform.system()


@cache
def keyring():
    """Whether the kernel can hold the passphrase for a few hours. Some
    containers have the program, but are not allowed to use it."""
    return bool(shutil.which("keyctl")) and not subprocess.run(
        ["keyctl", "describe", "@u"], capture_output=True).returncode


def password_check():
    """The program that checks the login password, or None."""
    path = os.environ.get("PATH", os.defpath) + ":/usr/sbin:/sbin"
    return shutil.which("unix_chkpwd", path=path)


def timed():
    """Whether the passphrase is to be kept for some hours only."""
    return bool(config.settings()["unlock_hours"])


def missing():
    """Packages to install before depot is of any use, or of full use."""
    found = [] if shutil.which("restic") else ["restic"]
    if timed() and platform.system() == "Linux" and not termux() and (
            not shutil.which("keyctl")):
        found.append("keyutils")
    return found


def installer():
    """The command that installs packages, and whether it needs root."""
    if termux():
        return ["pkg", "install", "-y"], False
    if platform.system() == "Darwin":
        return (["brew", "install"] if shutil.which("brew") else None), False
    for command in (["pacman", "-S", "--needed", "--noconfirm"],
                    ["apt-get", "install", "-y"], ["dnf", "install", "-y"],
                    ["zypper", "--non-interactive", "install"]):
        if shutil.which(command[0]):
            return command, True
    return None, False


def limits():
    """What does not work here."""
    found = []
    if not arch():
        found.append("system settings are not recorded, compared or applied; "
                     "that needs Arch Linux")
    if timed() and not keyring():
        found.append("the passphrase cannot be kept for some hours, so every "
                     "command that needs it asks; 'unlock_hours = 0' saves it")
    if not password_check():
        found.append("what needs your login password is refused: tidy, "
                     "release, offload --drop-skipped and changes through "
                     "'depot restic'")
    return found
