"""restic's progress: one line that updates itself on a terminal, plain lines
now and then for programs."""

import json
import os
import shutil
import sys
import time
from collections import deque

from depot import ui
from depot.config import Options

BAR, WIDTH, NAME = 20, 100, 20
MOST = 20       # errors to show one by one


def live():
    return sys.stdout.isatty() and os.environ.get("TERM") != "dumb"


def follow(stream, name):
    """Show the progress in restic's JSON lines; returns its summary and its
    last words, if it failed."""
    shown, summary, failure, errors = Line(name), {}, "", 0
    for raw in stream:
        try:
            m = json.loads(raw)
            kind = m["message_type"]
        except (ValueError, KeyError, TypeError):
            if text := raw.decode(errors="replace").strip():
                shown.above(text)
            continue
        if kind == "status":
            shown.update(m)
        elif kind == "summary":
            summary = m
        elif kind == "exit_error":
            failure = str(m.get("message"))
        elif kind == "error":
            errors += 1
            if errors <= MOST:
                about = m.get("error") or {}
                shown.above(f"warning: {about.get('message', m)}")
    if errors > MOST:
        shown.above(f"warning: {errors - MOST} more like these")
    shown.clear()
    if summary:
        ui.done(name, result(summary))
    return summary, failure


def result(m):
    """restic leaves out what is zero."""
    def get(key):
        return m.get(key, 0)
    if "data_added" not in m:       # a restore
        return (f"{ui.size(get('bytes_restored'))} in "
                f"{get('files_restored')} files")
    new = ui.size(get("data_added_packed") or get("data_added"))
    return (f"{ui.size(get('total_bytes_processed'))}, {new} "
            + ("would be uploaded" if Options.dry_run else
               f"uploaded in {ui.duration(get('total_duration'))}"))


class Line:
    def __init__(self, name):
        self.name, self.live = name, live()
        self.seen = deque()

    def update(self, m):
        done = m.get("bytes_done", m.get("bytes_restored", 0))
        total, now = m.get("total_bytes", 0), time.monotonic()
        part = min(m.get("percent_done", 0), 1)
        self.seen.append((now, done))
        while now - self.seen[0][0] > 30:
            self.seen.popleft()
        text = f"{part:4.0%}  {ui.size(done)} of {ui.size(total)}"
        if not self.live:
            ui.say(f"{self.name}: {text.strip()}")
            return
        if part == 1 and "bytes_done" in m:     # read, but not yet sent
            self.draw(part, text + "  sending the rest")
            return
        past, before = self.seen[0]
        if now - past > 3 and done > before:
            speed = (done - before) / (now - past)
            text += f"  {ui.size(speed)}/s"
            # A backup gives this once it has counted all files.
            if "seconds_remaining" in m or "bytes_restored" in m:
                text += f"  {ui.duration((total - done) / speed)} left"
        self.draw(part, text)

    def draw(self, part, text):
        room = min(shutil.get_terminal_size().columns - 1, WIDTH)
        name = ui.fit(self.name, NAME)
        full = round(part * BAR)
        line = [ui.paint("●", ui.CYAN), name]
        if 2 + NAME + 1 + BAR + 1 + len(text) <= room:
            line.append(ui.paint("━" * full, ui.CYAN)
                        + ui.paint("╌" * (BAR - full), ui.DIM))
        line.append(text[:max(room - NAME - 3, 0)])
        print("\r\x1b[2K" + " ".join(line), end="", flush=True)

    def clear(self):
        if self.live:
            print("\r\x1b[2K", end="", flush=True)

    def above(self, text):
        self.clear()
        ui.say(text)
