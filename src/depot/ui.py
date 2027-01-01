"""Questions and output, for terminals and for programs driving depot."""

import getpass
import os
import shutil
import subprocess
import sys
import textwrap
from urllib.parse import unquote

from depot.config import (HOME, ROOT, DepotError, Locked, NeedsConfirmation,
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


BOLD, DIM, RED, GREEN, YELLOW, CYAN = "1", "2", "1;31", "1;32", "1;33", "36"
STARTS = {"warning:": YELLOW, "note:": YELLOW, "dry run:": CYAN,
          "next:": GREEN, "depot:": RED}


def paint(text, colour, stream=None):
    """Colour, only where a person reads it."""
    if (not (stream or sys.stdout).isatty() or "NO_COLOR" in os.environ
            or os.environ.get("TERM") == "dumb"):
        return text
    return f"\x1b[{colour}m{text}\x1b[0m"


def say(*parts, stream=None):
    """Print a message; on a terminal, wrapped and with its kind in colour.
    Indented lines, such as lists and commands to copy, are never wrapped."""
    stream = stream or sys.stdout
    width = min(shutil.get_terminal_size().columns, 80)
    for text in " ".join(map(str, parts)).split("\n"):
        lines = [text]
        if stream.isatty() and len(text) > width and text[0] != " ":
            lines = textwrap.wrap(text, width, break_long_words=False,
                                  break_on_hyphens=False)
        start = next((s for s in STARTS if text.startswith(s)), None)
        if start:
            lines[0] = (paint(start, STARTS[start], stream)
                        + lines[0][len(start):])
        elif text.startswith("==") or text.endswith(":"):
            lines = [paint(x, BOLD, stream) for x in lines]
        print("\n".join(lines), file=stream)
    stream.flush()


def fit(text, width):
    return (text if len(text) <= width else text[:width - 1] + "…").ljust(width)


def done(name, text):
    """A step that is finished."""
    if sys.stdout.isatty():
        print(paint("✓", GREEN), fit(name, 20), text, flush=True)
    else:
        say(f"{name}: {text}")


def duration(seconds):
    if seconds < 60:
        return f"{seconds:.0f} s"
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def tilde(path):
    """Shorter, for messages."""
    return (f"~/{path.relative_to(HOME)}" if path.is_relative_to(HOME)
            else str(path))


def size(n):
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def count(n, noun="file"):
    return f"{n} {noun}" + ("" if n == 1 else "s")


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
    answer = input(paint(question, BOLD) + " [y/N] ")
    if answer.strip().lower() not in ("y", "yes"):
        raise NeedsConfirmation("cancelled")


def dry(text):
    """In a dry run, say what would happen and return True."""
    if Options.dry_run:
        say("dry run:", text)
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
        if about:
            say(about)
        return getpass.getpass(prompt + ": ")
    raise Locked("there is no terminal to type a password in; repeat "
                 "with --headless to ask in a window")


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
    raise Locked("no window can be opened to ask for a password; the user "
                 "has to run this in their own terminal, without --headless")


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
    return os.environ | {"SUDO_ASKPASS": str(ROOT / "bin/askpass"),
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
