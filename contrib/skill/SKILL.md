---
name: depot
description: Find, fetch, back up or clear the user's personal files with depot, their encrypted remote copy of the home folder, and move system settings between laptops. Use when a file is missing locally, when they ask to back up, sync, restore an old version, free disk space, or set up a new laptop.
---

Start with `depot status --json`. `depot COMMAND --help` lists options. Work
from names, sizes and dates; do not open personal files unless asked.

| Task | Command |
|---|---|
| Not connected | ask where the backup is, then `depot init --headless --repository ADDRESS`; add `--new` only if the user has no backup yet |
| Connect elsewhere | `depot disconnect`, then `init` |
| Unlock | `depot unlock --headless`: the user types into a window |
| Find a file | `depot find WORD...`; `remote`: not on this laptop, `partly`: a folder with some files missing, see `--remote` |
| Browse | `depot ls PATH` |
| Fetch | `depot pull PATH` |
| Old version | `depot pull PATH --at YYYY-MM-DD`, lands in `~/restored` |
| Save everything | `depot backup` |
| Free space | `depot offload PATH`, never `rm` |
| Match the other laptop | `depot pull --delete` |
| Direct restic | `depot restic ARG...`, only if nothing above fits |
| System settings | `depot system diff`, then `depot system apply --headless` |
| Several changes | `depot batch --headless 'CMD' 'CMD'` |
| New laptop | follow `depot guide new-laptop` step by step |
| Phone, borrowed computer, lost laptop, damaged backup | `depot guide recovery` |

`find`, `ls`, `status` and `system diff` take `--json`; use it to process the
result in a script, since plain text is shorter to read.

## Rules

- Never ask for, read, print or pass on the passphrase, the login password or
  `~/.config/depot/credentials`. `init --headless` asks for keys in windows.
- `status`, `find`, `ls`, `backup` and plain `pull PATH` need no preview. Before
  `offload`, `pull --delete`, `master` or `disconnect`, run it with `-n` and
  tell the user what it would do.
- Exit code 5 means that the last step was not done and the user has to agree to
  what was printed. Repeat with `--yes` only if they do.
- Exit code 4 with "locked": run `depot unlock --headless`. With "not approved"
  or a cancelled window: stop and ask.
- Use `--force` only with explicit agreement.
- `system apply`, `system save --root`, `tidy`, `release`, `--drop-skipped` and
  changing `depot restic` commands need the user's login password. Add
  `--headless`: a window shows the list and they type it. `--yes` does not help.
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

- depot needs the network, the kernel keyring and write access to `~/.config`,
  `~/.cache` and `~/.local`, so it does not work inside a command sandbox.
- Run `backup`, `offload`, large `pull`s, `system apply` and `batch` in the
  background, without a time limit or polling. They can take hours. The first
  three are safe to interrupt and repeat.
- `find` and `ls` work offline and locked, from the last known state.
- After `system diff`, go through "needs you" with the user: apply an item by
  name, or `depot system ignore ITEM` if it is specific to a laptop.
