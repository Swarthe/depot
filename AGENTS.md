# depot

Encrypted remote copy of the home folder: a thin Python wrapper around restic.
Standard library only. The repository is public: keep names, addresses, IDs and
personal rules in `~/.config/depot`, never here.

## Using depot for someone

The rest of this file is for changing depot itself. To set it up or use it:

1. If `~/.local/bin/depot` does not exist, clone this repository to a temporary
   folder and run its `install.sh`, which copies what is needed. The same
   updates depot.
2. Run `~/.local/bin/depot guide` and follow it. It covers connecting, daily
   use and what needs the user; `depot guide new-laptop` covers moving.

## State

In use: the first upload is done and was checked. Next: a test restore on
another laptop, then phone backup over adb into a repository of its own.

## Layout

- `bin/depot`: entry script; must run on a fresh Arch with nothing but Python.
  `bin/askpass`: window for sudo.
- `src/depot/cli.py`: options and short commands. `browse.py`: find, ls, status,
  due. `ops.py`: backup, offload, release, tidy. `fetch.py`: every kind of pull.
  `batch.py`: several commands, one approval.
  `restic.py`: restic calls and snapshot tags. `rules.py`: tells offline what
  the exclusion rules skip, for `status --skipped`. `index.py`: cached listings.
  `local.py`: local checks and deletion. `session.py`: passphrase, saved, in
  root's file (`vault.py`) or in the kernel keyring. `progress.py`: progress
  line. `system.py`: record of changes to stock Arch, and copies of `extra`
  folders outside home. `packages.py`: scan against pacman's mtree records.
  `plan.py`: compares with another laptop's record. `apply.py`: carries out the
  safe part, in the order given in `run()`. `ui.py`: messages, prompts, windows,
  sudo. `consent.py`: approval with the login password. `setup.py`: `init` and
  `disconnect`. `host.py`: what this system can do; ask it instead of testing
  for programs elsewhere.
- `rules/exclude.txt`: what the backup skips. `rules/system.txt`: which system
  files are common, laptop-specific or risky. Files of the same name in
  `~/.config/depot` add to them. `notes.md` there is the user's advice for
  agents, also printed by `depot guide TOPIC`.
- `contrib/s3/`: templates for a bucket policy and version expiry
- `docs/new-laptop.md`, `docs/recovery.md`, `docs/config.example.toml`
- `install.sh`: copies to `~/.local/lib/depot`, so changes here reach the
  `depot` command only when it is run again, or always after `--link`
- `contrib/skill/SKILL.md`: agent instructions, also printed by `depot guide`;
  keep them short
- `tests/run.sh`: end-to-end tests; needs `restic` in PATH

## Design

- Snapshots are home-relative, so user names may differ between laptops.
- Tags: `home` (whole home), `pending` then `offload` with `at=<path>` (kept
  for good), `seed` (first upload only), `released`.
- One master: `backup` refuses unless this laptop has seen the latest backup
  (`base` in the local state) or made it (`laptop=` tag). `pull --delete` or
  `master` sets `base`.
- `offload` moves the folder aside, compares it with a fresh listing of the
  snapshot (type, size, modification time), and only then deletes it. After a
  cut, repeating it puts the folder back first.
- `pull` completes and checks everything in `incoming/` before it changes home,
  and moves local files that it replaces to trash. Never restore into home
  directly: a killed restic leaves files of full size with wrong content.
  `OWN` in `fetch.py` is never pulled along with a folder.
- `find`, `ls` and `status` go through `index.latest`, which meanwhile asks the
  storage for a newer list, and never asks for a password.
- System changes and permanent deletion go through `consent.approve`, which
  `--yes` must never bypass. The one exception is the monthly tidy in `backup`,
  which never keeps less than the default settings. Call it and `ui.confirm`
  before the `ui.dry` check, so that `batch` can collect them in the preview.
- The daily key cannot erase old object versions; replaced versions expire
  after 90 days. An admin `scw` login on the same laptop can erase them.
- Used mostly through agents, mainly Claude Code, but tied to none: every
  changing command has `--dry-run`, asks through `ui.confirm` (exit code 5), and
  never needs a terminal with `--headless`. Keep output short and say what to
  run next, through `ui.say`: it wraps and colours on a terminal only.
- Sized for 300,000 files and more: in loops over a listing use `local.look`,
  not `Path`, and keep restic calls few, since each unlocks the repository.
- No hard limits where a warning will do; the user can override defaults.

## Rules for agents

- Never ask for, read or print the passphrase, or `passphrase` and
  `credentials` in `~/.config/depot`.
- Never work around an approval, for example with plain restic, sudo or scw.
- Do not use `--yes` unless the user has agreed after seeing the preview.
