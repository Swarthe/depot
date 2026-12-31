"""The user's own consent for what an agent must not do by itself.

System changes and permanent deletion need the login password, typed by the
user. --yes does not replace it, and neither does a face scan, which needs no
decision. One approval can cover a whole batch.
"""

import atexit
import contextlib
import fcntl
import os
import pwd
import shutil
import subprocess
import termios
import threading

from depot import config, host, ui
from depot.config import DepotError, Locked, Options

ROOM = 800          # bytes; pinentry breaks at about 1000
WIDTH = 160         # characters per line in a window
PROMPT = "Login password to approve"
SKIP = "Login password, or Enter to skip"
_parent = None      # process that started the private terminal
_optional = set()   # titles of requests that can be skipped
_sudo = None        # set to end the time in which sudo knows the password


def approve(title, items=(), root=False, risky=(), optional=False):
    """Return once the user has approved this and all its items: True if they
    were asked now, rather than for a whole batch.

    'risky' are those items that must not be overlooked. If 'optional', the
    caller goes on without approval, so a batch does not ask for this alone.
    """
    if optional:
        _optional.add(title)
    request = (title, list(items), root, list(risky))
    if Options.requests is not None:
        Options.requests.append(request)
    elif not Options.dry_run and not _covered(title, items):
        ask([request], prompt=SKIP if optional else PROMPT)
        return True
    return False


def needed(requests):
    return any(title not in _optional for title, *_ in requests)


def _covered(title, items):
    known = Options.approved.get(title)
    return known is not None and set(items) <= known


def _clean(text):
    """On one line and without invisible characters."""
    return "".join(c if c.isprintable() else
                   c.encode("unicode_escape").decode() for c in text)


def _lines(requests, commands, questions):
    """What to approve, the most important first."""
    lines = []
    if commands:
        lines += ["depot will run:"]
        lines += [f"{i}. {_clean(c)}" for i, c in enumerate(commands, 1)]
    risky = [x for *_, more in requests for x in more]
    if risky:
        lines += ["CAN COST YOU LOGIN, BOOT OR NETWORK:"]
        lines += [f"  {_clean(x)}" for x in risky]
    lines += ["Needs your approval:"]
    lines += [f"- {_clean(title)}" for title, *_ in requests]
    lines += [f"- {_clean(q)}" for q in questions]
    lines += [f"  {_clean(x)}" for _, items, _, more in requests
              for x in items if x not in more]
    return lines


def _fit(lines, risky):
    """What fits in a window, and where the rest is."""
    path = config.STATE / "approval.txt"
    room, shown = ROOM - len(ui.encode(str(path)).encode()), []
    for line in lines:
        short = line if len(line) < WIDTH else line[:WIDTH] + " (cut)"
        room -= len(ui.encode(short + "\n").encode())
        if room < 0:
            break
        shown.append(short)
    if shown == lines:
        return "\n".join(lines)
    config.save(path, "\n".join(lines).encode())
    hidden = sum(f"  {_clean(x)}" not in shown for x in risky)
    warning = f", {hidden} OF THEM RISKY" if hidden else ""
    return "\n".join([*shown, f"... {len(lines) - len(shown)} more "
                              f"lines{warning}. Everything is in {path}"])


def ask(requests, commands=(), questions=(), prompt=PROMPT):
    """Show everything at once and take one password for all of it."""
    lines = _lines(requests, commands, questions)
    risky = [x for *_, more in requests for x in more]
    text = _fit(lines, risky) if Options.headless else "\n".join(lines)
    word = _login(prompt, text)
    for title, items, *_ in requests:
        Options.approved.setdefault(title, set()).update(items)
    Options.agreed.update(questions)
    if any(root for _, _, root, _ in requests):
        _open_sudo(word)


def _login(prompt, text=""):
    """The login password, typed and checked."""
    if not host.password_check():
        raise DepotError("this needs your login password, which cannot be "
                         "checked on this system; do it on your laptop")
    for _ in range(3):
        word = ui.secret(prompt, text)
        if not word:
            break
        if _correct(word):
            return word
        ui.say("wrong password")
    raise Locked("not approved, so this was not done")


@contextlib.contextmanager
def root(prompt):
    """sudo for depot's own use, approving nothing else. Asks only if sudo is
    not open already, and closes it again."""
    if _sudo:
        yield
        return
    if host.password_check():       # otherwise sudo asks by itself
        _open_sudo(_login(prompt))
    try:
        yield
    finally:
        close_sudo()


def _correct(word):
    """Check the login password alone, as pam_unix does for a user."""
    helper = host.password_check()
    name = pwd.getpwuid(os.getuid()).pw_name
    return subprocess.run([helper, name, "nonull"], capture_output=True,
                          input=word.encode() + b"\0").returncode == 0


def _open_sudo(word):
    """Let sudo remember the password until close_sudo() or depot ends."""
    global _sudo
    if not os.getuid() or not shutil.which("sudo"):
        return
    subprocess.run(["sudo", "-S", "-p", "", "-v"], capture_output=True,
                   input=word.encode() + b"\n")
    done = _sudo = threading.Event()

    def renew():
        while not done.wait(60):
            subprocess.run(["sudo", "-n", "-v"], capture_output=True)

    threading.Thread(target=renew, daemon=True).start()
    atexit.register(close_sudo)


def close_sudo():
    global _sudo
    if _sudo:
        _sudo.set()
        _sudo = None
        subprocess.run(["sudo", "-k"], capture_output=True)


def private_terminal():
    """Continue in a child with a terminal of its own.

    sudo remembers a password per terminal. This way one password covers
    pacman, paru and makepkg, and no process outside depot can use it.
    Returns the child's exit code, or None in the child.
    """
    global _parent
    ours, theirs = os.openpty()
    pid = os.fork()
    if pid:
        os.close(theirs)
        threading.Thread(target=_relay, args=(ours,), daemon=True).start()
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    # 'ours' stays open here, so that killing the parent does not hang up on
    # a running pacman. go_on() stops before the next step instead.
    _parent = os.getppid()
    os.setsid()
    fcntl.ioctl(theirs, termios.TIOCSCTTY, 0)
    return None


def _relay(terminal):
    """Show what programs write to the private terminal, such as a prompt."""
    try:
        while data := os.read(terminal, 4096):
            os.write(2, data)
    except OSError:
        pass


def go_on():
    """Call between steps: stops if the calling depot was killed."""
    if _parent and os.getppid() != _parent:
        raise DepotError("stopped, because depot was killed; repeat it to "
                         "do the rest")
