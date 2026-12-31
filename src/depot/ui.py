"""Questions and output, for terminals and for programs driving depot."""

import getpass
import os
import shutil
import subprocess
import sys
from urllib.parse import unquote

from depot.config import (ROOT, DepotError, Locked, NeedsConfirmation,
                          Options)

# Ways to ask in a window, best first. Any may be missing or lack libraries.
PINENTRIES = ("pinentry-qt", "pinentry-gtk", "pinentry-gnome3",
              "pinentry-qt5", "pinentry-gtk-2")
DIALOGS = (("zenity", "--entry", "--hide-text", "--title", "depot",
            "--text"),
           ("kdialog", "--title", "depot", "--password"))
TK = ("import sys, tkinter as t, tkinter.simpledialog as d; r = t.Tk(); "
      "r.withdraw(); s = d.askstring('depot', sys.argv[1], show='*'); "
      "sys.exit(1) if s is None else print(s)")


def size(n):
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def confirm(question, yes):
    """Return if the user agrees. A batch asks for all its commands at once."""
    if Options.requests is not None and not yes:
        Options.questions.append(question)
    if yes or Options.dry_run or question in Options.agreed:
        return
    if not sys.stdin.isatty():
        raise NeedsConfirmation(
            f"needs confirmation: {question}\nnot done; show the user the "
            "lines above, and repeat with --yes if they agree")
    if input(f"{question} [y/N] ").strip().lower() != "y":
        raise NeedsConfirmation("cancelled")


def dry(text):
    """In a dry run, say what would happen and return True."""
    if Options.dry_run:
        print("dry run:", text)
    return Options.dry_run


def show(items, limit=20):
    for line in items[:limit]:
        print("   ", line)
    if len(items) > limit:
        print(f"    ... and {len(items) - limit} more")


def secret(prompt, about=""):
    """Ask on the terminal, or in a window with --headless."""
    if Options.headless:
        return _window(f"{about}\n\n{prompt}" if about else prompt)
    if sys.stdin.isatty():
        print(about, end="\n" if about else "", flush=True)
        return getpass.getpass(prompt + ": ")
    raise Locked("there is no terminal to type a secret in; repeat with "
                 "--headless to ask in a window")


def _window(prompt):
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        for name in PINENTRIES:
            answer = _pinentry(name, prompt)
            if answer is not None:
                return answer
        commands = [[*c, prompt] for c in DIALOGS]
        for cmd in commands + [[sys.executable, "-c", TK, prompt]]:
            try:
                out = subprocess.run(cmd, capture_output=True, text=True)
            except FileNotFoundError:
                continue
            if out.returncode == 0:
                return out.stdout.removesuffix("\n")
            if out.returncode == 1 and "Traceback" not in out.stderr and (
                    "cannot open display" not in out.stderr):
                raise Locked("the password window was cancelled")
    raise Locked("no window can be opened to ask for a secret; the user has "
                 "to run this in their own terminal, without --headless")


def encode(text):
    """Text for pinentry, which breaks on lines of 1000 bytes and more."""
    return text.replace("%", "%25").replace("\n", "%0A")


def _pinentry(program, prompt):
    """The answer, or None if this program is missing or does not work."""
    script = (f"SETTITLE depot\nSETDESC {encode(prompt)}"
              + "\nSETPROMPT \nSETTIMEOUT 300\nGETPIN\nBYE\n")
    try:
        out = subprocess.run([program], input=script, capture_output=True,
                             text=True)
    except FileNotFoundError:
        return None
    for line in out.stdout.splitlines():
        if line.startswith("D "):
            return unquote(line[2:])
        # Cancelled, not confirmed or timed out, rather than broken.
        if line.startswith("ERR") and line.split()[1] in (
                "83886179", "83886194", "83886142"):
            raise Locked("the password window was cancelled or timed out")
    return None


def sudo_env():
    """With --headless, sudo asks in a window and git does not ask."""
    if not Options.headless:
        return dict(os.environ)
    return os.environ | {"SUDO_ASKPASS": str(ROOT / "bin-askpass"),
                         "GIT_TERMINAL_PROMPT": "0",
                         "GIT_SSH_COMMAND": "ssh -oBatchMode=yes"}


def run(*cmd):
    sys.stdout.flush()
    return subprocess.run(cmd)


def sudo(*cmd, **kwargs):
    sys.stdout.flush()
    prefix = ["sudo"] if os.getuid() else []
    if prefix and not shutil.which("sudo"):
        raise DepotError("sudo is not installed; install it as root")
    if prefix and Options.headless:
        prefix.append("-A")
    return subprocess.run([*prefix, *cmd], env=sudo_env(), **kwargs)
