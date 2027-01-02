"""The exclusion rules as restic reads them, to tell without the storage which
local files a backup would skip. restic itself decides what is uploaded."""

import os
import re
from functools import cache

from depot.config import HOME
from depot.index import within
from depot.restic import rule_files, skipped_folders

TAG = b"Signature: 8a477f597d28d172789f06886806bc55"
TOKEN = re.compile(r"\\(.)|\[(\^?)((?:\\.|[^]\\])+)\]|([*?])|(.)", re.DOTALL)


def _piece(found):
    escaped, no, chars, wild, plain = found.groups()
    if chars:
        return f"[{no}" + re.sub(r"(?<!\\)\[", r"\[", chars) + "]"
    if wild:
        return "[^/]*" if wild == "*" else "[^/]"
    return re.escape(escaped or plain)


def _regex(pattern):
    """One rule, for an absolute path or anything below it."""
    parts = ["**"] * (not pattern.startswith("/"))
    parts += [x for x in pattern.split("/") if x]
    return "".join("(?:/[^/]+)*" if x == "**" else "/" + TOKEN.sub(_piece, x)
                   for x in parts) + "(?:/.*)?"


def _load():
    """Regular expressions in order, and whether each skips or re-includes."""
    groups = []
    for path in rule_files():
        for line in map(str.strip, path.read_text().splitlines()):
            if not line or line.startswith("#"):
                continue
            skip = not line.startswith("!")
            if not groups or groups[-1][0] != skip:
                groups.append((skip, []))
            groups[-1][1].append(
                _regex(os.path.expandvars(line.removeprefix("!"))))
    return [(skip, re.compile("|".join(parts), re.DOTALL))
            for skip, parts in groups]


@cache
def _marked(folder):
    """Whether a file in it says that its content is to be skipped."""
    if os.path.lexists(f"{folder}/.nobackup"):
        return True
    try:
        with open(f"{folder}/CACHEDIR.TAG", "rb") as f:
            return f.read(len(TAG)) == TAG
    except OSError:
        return False


def reader(cfg):
    """A function that tells whether a path is skipped, if what is above it
    is not."""
    groups, folders = _load(), [str(f) for f in skipped_folders(cfg)]

    def skips(rel):
        path, skip = f"{HOME}/{rel}", False
        for value, regex in groups:
            if skip != value and regex.fullmatch(path):
                skip = value
        return (skip or any(within(path, f) for f in folders)
                or _marked(os.path.dirname(path)) or _marked(path))
    return skips
