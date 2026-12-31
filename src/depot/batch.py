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
        print(f"== preview: {name}", flush=True)
        if code := _call(args):
            print("nothing was run")
            return code
    requests, Options.requests = Options.requests, None
    if only_preview:
        return 0

    Options.dry_run = False
    questions = [] if yes else Options.questions
    if requests:
        consent.ask(requests, names, questions)
    else:
        ui.show(questions, 100)
        ui.confirm(f"Run these {len(names)} commands?", yes)
        Options.agreed.update(questions)
    worst = 0
    for i, (name, args) in enumerate(zip(names, parsed), 1):
        consent.go_on()
        print(f"== {name}", flush=True)
        Options.dry_run = getattr(args, "dry_run", False)
        if yes:
            args.yes = True
        code = _call(args)
        if code not in (0, 3):      # 3: backed up, some files unreadable
            if names[i:]:
                print("not run: " + "; ".join(names[i:]))
            return code
        worst = max(worst, code)
    return worst


def _call(args):
    try:
        return args.func(args) or 0
    except DepotError as e:
        sys.stdout.flush()
        print(f"depot: {e}", file=sys.stderr)
        return e.code
