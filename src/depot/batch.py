"""Several commands with one preview and one approval."""

import shlex
import sys

from depot import consent, ui
from depot.config import DepotError, Options


def run(lines, parser, yes):
    words = [w for w in (shlex.split(x, comments=True) for x in lines) if w]
    parsed = [parser.parse_args(w) for w in words]
    names = [shlex.join(w) for w in words]
    if not parsed or any(a.command == "batch" for a in parsed):
        raise DepotError("give one or more other commands")

    only_preview = Options.dry_run
    Options.dry_run, Options.requests = True, []
    for name, args in zip(names, parsed):
        ui.say(f"== preview: {name}")
        if code := _call(args):
            ui.say("nothing was run")
            return code
    requests, Options.requests = Options.requests, None
    if only_preview:
        return 0

    Options.dry_run = False
    questions = [] if yes else Options.questions
    if consent.needed(requests):
        consent.ask(requests, names, questions)
    else:
        ui.show(questions, 100)
        ui.confirm(f"Run these {len(names)} commands?", yes)
        Options.agreed.update(questions)
    worst = 0
    for i, (name, args) in enumerate(zip(names, parsed), 1):
        consent.go_on()
        ui.say(f"== {name}")
        Options.dry_run = getattr(args, "dry_run", False)
        if yes:
            args.yes = True
        code = _call(args)
        if code not in (0, 3):      # 3: backed up, some files unreadable
            if names[i:]:
                ui.say("not run: " + "; ".join(names[i:]))
            return code
        worst = max(worst, code)
    return worst


def _call(args):
    try:
        return args.func(args) or 0
    except DepotError as e:
        sys.stdout.flush()
        ui.say("depot:", e, stream=sys.stderr)
        return e.code
