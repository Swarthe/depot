"""Commands that only look: find, ls, status and due."""

import json
import sys
import time
from datetime import date

from depot import config, fetch, index, local, rules, session, ui
from depot.config import HOME, DepotError, Options, Usage
from depot.restic import Restic, escape

LARGE = 50 * 10**6


def row(e):
    where = "remote" if local.look(e.path) is None else "local"
    return {"path": e.path, "type": e.type, "size": e.size,
            "modified": time.strftime("%F", time.localtime(e.mtime / 1e9)),
            "where": where}


def rows(found, known, limit):
    """What to show of these entries, and how many are left out."""
    more, found = len(found) - limit, found[:limit]
    # Folders that are here, but not with all their files.
    partly = set() if all(e.type != "dir" for e in found) else (
        local.folders_of(p for p in known if local.look(p) is None))
    shown = [row(e) for e in found]
    for r in shown:
        if r["where"] == "local" and r["path"] in partly:
            r["where"] = "partly"
    return shown, more


def emit(shown, more, as_json):
    if more > 0:
        print(f"{more} more; raise --limit", file=sys.stderr)
    if as_json:
        print(json.dumps(shown, ensure_ascii=False))
        return
    for r in shown:
        mark = "/" if r["type"] == "dir" else ""
        amount = "" if mark and not r["size"] else ui.size(r["size"])
        where = f"{r['where']:<7}"
        if r["where"] != "local":
            where = ui.paint(where, ui.YELLOW if mark else ui.CYAN)
        name = f"~/{r['path']}{mark}"
        name = ui.paint(name, ui.BOLD) if mark else name
        print(f"{where}{amount:>10}  {r['modified']}  {name}")


def find(args):
    words = [w.lower() for w in args.words]
    if args.old:
        find_old(args, words)
        return

    def search(src):
        known = index.merged(None, src)
        matching = sorted(p for p in known
                          if all(w in p.lower() for w in words))
        hits = {p: known[p] for p in matching
                if not (args.remote and local.look(p))}
        # A folder that is listed stands for everything in it.
        found = [e for p, e in hits.items()
                 if args.all or p.rpartition("/")[0] not in hits]
        return bool(matching), *rows(found, known, args.limit)

    matching, shown, more = index.latest(search)
    if not shown:
        ui.say("everything that matches is on this laptop" if matching else
               "nothing in the latest backup or in offloaded folders; "
               + fetch.deleted_hint(args.words[0]), stream=sys.stderr)
    emit(shown, more, args.json)


def find_old(args, words):
    """What is neither here nor in the latest backup, but in an older one."""
    if args.remote:
        raise Usage("--old cannot be combined with --remote")
    restic, last = Restic(config.load(), lock=False), {}
    known = index.merged(restic, index.refresh(restic))
    longest = escape(max(words, key=len))[1:]
    for snap, e in index.every(restic, f"*{longest}*", "-i"):
        if all(w in e.path.lower() for w in words):
            last[e.path] = snap, e
    gone = {p: x for p, x in sorted(last.items())
            if p not in known and local.look(p) is None}
    found = []
    for path, (snap, e) in gone.items():
        if not args.all and path.rpartition("/")[0] in gone:
            continue
        if e.type == "dir":
            e = e._replace(size=sum(
                x.size for p, (s, x) in gone.items()
                if s is snap and x.type != "dir" and index.within(p, path)))
        found.append(row(e) | {"where": "old", "last_in": f"{snap.time:%F}"})
    shown, more = found[:args.limit], len(found) - args.limit
    if more > 0:
        print(f"{more} more; raise --limit", file=sys.stderr)
    if args.json:
        print(json.dumps(shown, ensure_ascii=False))
        return
    for r in shown:
        print(f"last in {r['last_in']}{ui.size(r['size']):>10}  ~/{r['path']}"
              + ("/" if r["type"] == "dir" else ""))
    ui.say("to get one back, into ~/restored: depot pull PATH --old" if shown
           else "no deleted file matches; 'depot find' without --old searches "
                "the others", stream=sys.stderr)


def ls(args):
    rel = local.relative(args.path or HOME)
    prefix = rel + "/" if rel else ""

    def browse(src):
        known, sizes = index.merged(None, src), {}
        for path, e in known.items():
            if path.startswith(prefix) and path != rel:
                top = prefix + path[len(prefix):].partition("/")[0]
                sizes[top] = sizes.get(top, 0) + (
                    e.size if e.type != "dir" else 0)
        # A folder that only an offload knows has no entry of its own.
        found = [known[p]._replace(size=sizes[p]) if p in known else
                 index.Entry(p, "dir", sizes[p],
                             max(e.mtime for q, e in known.items()
                                 if q.startswith(p + "/")), 0o700)
                 for p in sorted(sizes)]
        if rel in known and known[rel].type != "dir":
            found = [known[rel]]
        if not found:
            raise DepotError(f"nothing in the backup under ~/{rel}")
        return rows(found, known, args.limit)

    emit(*index.latest(browse), args.json)


def key_warning(cfg):
    if not cfg["key_expires"]:
        return None
    try:
        last = date.fromisoformat(str(cfg["key_expires"]))
    except ValueError:
        return "key_expires is not a date like 2027-12-31"
    days = (last - date.today()).days
    if days > 30:
        return None
    return (f"storage key expires in {days} days" if days >= 0
            else "storage key has expired")


def status(args):
    state, cfg = config.read_state(), config.load()
    warnings = [key_warning(cfg), local.low_space()]

    def remote(src):
        """The part that depends on the list of backups."""
        if not src.home:
            return {}, None, []
        return ({"master": state.get("base") == src.home.key,
                 "latest_backup": f"{src.home.time:%F %H:%M}",
                 "latest_from": src.home.machine,
                 "offloaded": index.offloaded(src)},
                *(left_out(src, state) if args.skipped else (None, [])))

    try:
        known, skipped, waiting = index.latest(remote)
    except DepotError as e:
        known, skipped, waiting = {}, None, []
        warnings.append(str(e))
    if skipped is not None and not Options.dry_run:
        config.write_state(skipped=[x["path"] for x in skipped])
    warnings += [f"{ui.size(b)} in {p}, delete it when not needed"
                 for p, b in local.leftovers().items()]
    for rel, aside in local.interrupted():
        warnings.append(
            f"an offload of ~/{rel} is running or was interrupted; "
            f"{aside} may hold files that are in no backup. "
            + ("Compare the two before deleting it"
               if local.look(rel) else "Repeat the offload to put it back"))
    if cfg["sudo"] and session.saved():
        warnings.append("the passphrase is still in a plain file; "
                        "'depot unlock' puts it behind your login password")
    if state.get("incomplete"):
        warnings.append("the last backup left out files that it could not "
                        "read; 'depot backup' lists them")
    last = state.get("last_backup")
    info = {"unlocked": session.unlocked(),
            "days_since_backup":
                round((time.time() - last) / 86400, 1) if last else None,
            "master": None, "latest_backup": None, "latest_from": None,
            "offloaded": []} | known | {
            "warnings": [x for x in warnings if x]}
    if args.json:
        if args.skipped:
            info |= {"skipped": skipped, "not_backed_up_yet": waiting}
        print(json.dumps(info, ensure_ascii=False))
        return
    show(info)
    if waiting:
        ui.say("new since the latest backup, so the next one takes them:")
        ui.show([f"{ui.size(x['size']):>10}  {x['path']}" for x in waiting])
    if skipped is not None:
        ui.say("never backed up, because of the rules:")
        ui.show([f"{ui.size(x['size']):>10}  {x['path']}"
                 + ("  (not listed before)" if x["first_listed"] else "")
                 for x in skipped] or ["none over 50 MB"], 40)


def show(info):
    info["offloaded"] = [
        f"~/{x['path']} (" + (f"{x['missing']} of {ui.count(x['files'])} only "
                              "remote)" if x["missing"] else "also here)")
        for x in info["offloaded"]]
    for key, value in info.items():
        if not isinstance(value, list):
            value = [value if isinstance(value, float) else
                     {True: "yes", False: "no", None: "none yet"}.get(
                         value, value)]
        elif key == "warnings":
            value = [ui.paint(x, ui.YELLOW) for x in value]
        label = ui.paint(f"{key.replace('_', ' ') + ':':<19}", ui.BOLD)
        # One item per line, below each other.
        print(label + f"\n{'':19}".join(map(str, value or ["none"])))


def left_out(src, state):
    """Large local items that the latest backup lacks: first what the rules
    skip, then what is only newer than that backup."""
    absent, _ = local.compare("", index.listing(None, src.home))
    skips, skipped, waiting = rules.reader(config.load()), [], []
    for top in absent:
        size, items = 0, local.walk(top)
        try:
            path, st = next(items)
            while True:
                if skip := skips(path):
                    skipped.append((local.tree_size(HOME / path), path))
                elif local.kind(st) != "dir":
                    size += st.st_size
                path, st = items.send(skip)
        except StopIteration:
            waiting.append((size, top))
    known = set(state.get("skipped", []))
    return ([{"path": p, "size": b, "first_listed": p not in known}
             for b, p in sorted(skipped, reverse=True) if b > LARGE],
            [{"path": p, "size": b}
             for b, p in sorted(waiting, reverse=True) if b > LARGE])


def due(args):
    """Stays offline, since a status bar runs it all the time."""
    if not config.repository():
        return
    cfg, last = config.load(), config.read_state().get("last_backup")
    days = (time.time() - last) / 86400 if last else None
    texts = [key_warning(cfg)]
    if cfg["remind_days"] and (days is None or days > cfg["remind_days"]):
        texts.insert(0, f"{days:.0f} days" if last else "no backup")
    if any(texts):
        print(", ".join(filter(None, texts)))
