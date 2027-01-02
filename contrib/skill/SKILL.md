---
name: depot
description: Find, fetch, back up or clear the user's personal files with depot, their encrypted remote copy of the home folder, and move system settings between laptops. Use when a file is missing locally, when they ask to back up, sync, restore an old version, free disk space, or set up a new laptop.
---

Start with `depot status --json`; if it says "not connected", see "Connecting"
below. A note on stderr says if it, `find` or `ls` had to use an older list, as
when offline or locked. Paths in `--json` start at home: put `~/` in front.
`depot COMMAND --help` lists options.
Work from names, sizes and dates; do not open personal files unless asked. If
the shell does not find `depot`, use `~/.local/bin/depot`. If
`~/.config/depot/notes.md` exists, read it: it is the user's own advice.

| Task | Command |
|---|---|
| Connect elsewhere | `depot disconnect`, then `init` |
| Unlock, if "locked" | `depot unlock --headless`: the user types into a window |
| Find a file | `depot find WORD...`; `remote`: not on this laptop, `partly`: a folder with some files missing, see `--remote` |
| Browse, sizes | `depot ls [PATH]`, one level, with the total size of each folder |
| Fetch | `depot pull PATH` |
| Old version | `depot pull PATH --at YYYY-MM-DD`, lands in `~/restored` |
| Deleted file | `depot find --old WORD...`, then `depot pull PATH --old`, lands in `~/restored` |
| Save everything | `depot backup --headless`: a window may ask for the login password, to save root-only system files; the user can cancel it and the backup goes on |
| What is not backed up | `depot status --skipped`: what the rules skip, and apart from that what is only new, so the next backup takes it. It lists items over 50 MB, but no rule goes by size; the rules are in depot's `rules/exclude.txt` and `~/.config/depot/exclude.txt` |
| Free space | `depot offload PATH`, never `rm`; `backup` and `pull` then leave it alone |
| Keep what is only online | `depot offload --remote PATH`, for a path that is not on this laptop but in a backup, deleted ones included; uploads and deletes nothing |
| Match the other laptop | `depot pull --delete` |
| Direct restic | `depot restic ARG...`, only if nothing above fits |
| System settings | `depot system diff`, then `depot system apply --headless` |
| Several changes | `depot batch --headless 'CMD' 'CMD'` |
| New laptop | follow `depot guide new-laptop` step by step |
| Phone, borrowed computer, lost laptop, damaged backup | `depot guide recovery` |

`find`, `ls`, `status` and `system diff` take `--json`; use it to process the
result in a script, since plain text is shorter to read.

## Connecting

Ask the user which of these they have, then run it, first with `-n`:

- a folder with `config.toml` and `credentials`, saved from their password
  manager: `depot init --headless --from DIR`. Do not open `credentials`;
  offer to delete the folder afterwards.
- only the address: `depot init --headless --repository ADDRESS`
- no backup yet: the second one with `--new`, and an address where it should go

Windows then ask the user for the storage key, if needed, the passphrase, and
the login password if programs have to be installed. Say so before you run it.
`depot disconnect` undoes it.

## Rules

- Never ask for, read, print or pass on the passphrase, the login password, or
  `passphrase` and `credentials` in `~/.config/depot`. `init --headless` asks
  for keys in windows. To replace the storage key: `disconnect`, then `init`
  with the address.
- `status`, `find`, `ls`, `backup` and plain `pull PATH` need no preview. Before
  `offload`, `pull --delete`, `master` or `disconnect`, run it with `-n` and
  tell the user what it would do.
- Exit code 5 means that the last step was not done and the user has to agree to
  what was printed. Repeat with `--yes` only if they do. If they already agreed
  to the preview, add `--yes` at once.
- `backup` lists what is gone since the last one. If it is a lot, tell the user:
  older backups have it for a limited time. It stops with exit code 5, before
  any upload, only if over half is gone or this laptop never fetched everything.
- Exit code 3 means that the backup was made, but without the files named in its
  warnings. Tell the user which.
- Exit code 4 with "locked" or "wrong passphrase": repeat the command with
  `--headless` if it says so, otherwise run `depot unlock --headless`. With "not
  approved" or a cancelled window: stop and ask.
- Use `--force` only with explicit agreement.
- `system apply`, `tidy`, `release`, `--drop-skipped` and changing `depot
  restic` commands need the user's login password. Add `--headless`: a window
  shows the list and they type it. `--yes` does not help.
- Keep prompts few. Put everything that needs approval into one `batch`, such as
  `depot batch --headless 'pull video/x' 'release video/x' 'tidy'`. It previews
  all, asks once, runs in order and stops at the first failure. The password
  also covers the questions that would otherwise exit with 5.
- A batch previews every command as things are now. A command that needs the
  result of an earlier one, such as `backup` after `master`, goes in the next
  batch.
- Never get around an approval with plain `restic`, `sudo`, `pacman`, `scw` or
  by editing depot.
- If no window can open, ask the user to run the command in their own terminal.
- `rm` followed by `backup` deletes the remote copy too, in time.

## Practical

- depot needs the network and write access to `~/.config`, `~/.cache` and
  `~/.local`, so it does not work inside a command sandbox.
- Run `backup`, `offload`, large `pull`s, `system apply` and `batch` in the
  background, without a time limit or polling. They can take hours. The first
  three are safe to interrupt and repeat. After a cut, look at the warnings of
  `depot status` before you delete anything of depot's.
- `find`, `ls` and `status` also work offline and locked, from a saved list.
- After `system diff`, go through "needs you" with the user: apply an item by
  name, or `depot system ignore ITEM` if it is specific to a laptop.
