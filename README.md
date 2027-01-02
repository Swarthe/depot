# depot

Encrypted remote copy of the home folder, with one master laptop at a time.

    depot backup              save everything, deletions included; also
                              deletes old history once a month
    depot status              last backup, offloaded folders
    depot status --skipped    large items that the rules skip, and new ones
                              that the next backup takes
    depot find WORD...        search names, also offline and locked
    depot guide               instructions for AI agents
    depot ls [PATH]           list a folder as backed up
    depot pull PATH           fetch what is missing here
    depot pull PATH --at 2027-01-31    old version, into ~/restored
    depot find --old WORD...  search deleted files in older backups
    depot pull PATH --old     get one back, into ~/restored
    depot pull --delete       make this laptop match the latest backup
    depot offload PATH        clear a folder here, keep it remotely for good
    depot release PATH        stop keeping an offloaded folder for good
    depot tidy                delete old history now
    depot check --read 5%     verify the repository
    depot system diff         compare with the other laptop's system
    depot system apply        apply what is safe, list the rest
    depot system ignore PATH  treat a file or package:NAME as hardware
    depot due                 days since the backup, if it is overdue
    depot lock                forget the passphrase on this device
    depot unlock              type it again

Plain `rm` followed by `backup` deletes remotely as well; history keeps the
file for up to 12 months. Use `offload` to free space. `backup` and `status`
warn when less than 15% of the disk with your home folder is free.

`backup` lists what is gone since the last one and goes on. It asks first, or
stops with exit code 5 if it cannot, only if over half of the backup is gone or
if this laptop has not fetched everything. Nothing is uploaded until you agree.

`find`, `ls` and `status` check for a newer backup first. Without an answer
within 4 seconds, or if that would take a password, they say so and use the list
that is saved here, and do not try the network again for 5 minutes.

History keeps 7 daily, 4 weekly and 12 monthly backups, as set in `config.toml`.
`backup` deletes the rest once a month without asking, but only if the settings
keep at least that much, since a program could have changed them. For less, run
`depot tidy`, which needs your login password.

    depot batch 'CMD' 'CMD'   preview several, approve once, run in order

Every command takes `-n`/`--dry-run`. Limits are defaults, not rules: `--force`,
`--everything` and named items override them, after a warning.

`offload --remote` is for what is in a backup but not on this laptop, deleted
files included: it keeps the online copy for good, as in the last backup that
has it, and uploads and deletes nothing. Offloaded folders stay remote without
further questions.

A plain `pull` leaves offloaded folders where they are, unless you name them or
add `--with-offloaded`. It downloads into `~/.local/share/depot/incoming` and
moves files into place only when all have arrived and match. After a cut, repeat
it to continue. Local files that it replaces or removes go to
`~/.local/share/depot/trash`, which is never emptied; `depot status` shows its
size. It never touches this laptop's own `config.toml` and `credentials`, unless
you name the file.

## Install

With an AI agent: "Set up depot from https://github.com/Swarthe/depot", and say
where your saved `config.toml` and `credentials` are, if you have them. It finds
its instructions in `AGENTS.md`. By hand:

```sh
git clone https://github.com/Swarthe/depot
depot/install.sh        # copies depot to ~/.local/lib
depot init
```

The clone can be deleted afterwards. To update, pull or clone again and repeat
`install.sh`. `install.sh --link` runs depot from the clone instead, for working
on depot itself.

It needs Python 3.11 or newer. `depot init` installs restic, asks for the
address and the storage key, finds out whether a backup exists there, and
connects to it or offers to create one. From an existing backup it takes over
your settings and rules. It can be repeated.

    depot init --repository s3:https://HOST/BUCKET/laptop
    depot init --from DIR     saved config.toml and credentials
    depot init --new          create a backup without asking
    depot disconnect          forget the backup and its keys on this device

Any restic repository works, such as a folder. For Scaleway or another S3
storage, turn on versioning and see `contrib/s3/` for a bucket policy and an
expiry rule that keep a stolen daily key from erasing the history.

Everything works on Arch Linux. Elsewhere depot says what it cannot do: system
settings need Arch, keeping the passphrase in memory only needs the Linux
keyring, and approval needs PAM's `unix_chkpwd`. Other systems are untested.

## Passwords and approval

`depot` asks for passwords on the terminal. With `--headless` it opens a window
instead, using whichever of pinentry, zenity, kdialog or Python's Tk works; if
none does, use a terminal.

`depot init` saves the backup passphrase in `~/.config/depot/passphrase`, next
to the storage key, so that backups never ask for it. Any program running as you
can read both, and with them the whole backup, including files that are no
longer on this device. So can whoever takes the device, unless its disk is
encrypted. The file is not backed up: keep the passphrase elsewhere too.

To keep it in memory only, set `unlock_hours` to a number of hours and run
`depot lock`, then `depot unlock` whenever it is needed.

Or keep it where only root can read it. A program can then use the backup only
within the hours after you have typed your login password. In `config.toml`:

    sudo = true
    unlock_hours = 1

and run `depot unlock`, which moves the passphrase to `/var/lib/depot`. Any
command that opens the backup asks when the time is over; `find`, `ls` and
`status` never do. This is only as strong as `sudo`: it does not help if a face
scan is enough for that, or if you are in the groups `docker` or `disk`, and it
does not stop a program that records what you type. The file is not encrypted,
so the disk should be.

These need your login password each time, and `--yes` does not replace it:

- `system apply`
- `init`, if it installs programs
- `tidy`, `release`, and `depot restic` with anything that can change the
  repository or local files
- `offload --drop-skipped`, which deletes files without a copy

The prompt lists what will happen, risky items first. A window has little room:
if not everything fits, it says so and names a file with the full list.
`depot batch` puts any number of commands
behind one prompt: it previews all, asks once, runs them in order and stops at
the first failure. If a step turns out to need more than you approved, it asks
again.

During an approved run `sudo` remembers the password in a private terminal that
only depot's programs share, and forgets it at the end.

This stops an agent that uses `depot`, not a program set on getting around it:
anything running as you can call restic with the same key. Two limits hold even
then. System changes need `sudo`, and the storage key cannot erase replaced or
deleted versions, which stay for 90 days (`docs/recovery.md`). Two things weaken
them: a face scan that is enough for `sudo`, and an administrator login of `scw`
on the laptop.

## Overdue backups

`depot due` prints a short text, such as `9 days`, once the last backup is older
than `remind_days`, or if the storage key expires within 30 days, and otherwise
nothing. It never uses the network or the passphrase, so a status bar can run
it. For polybar:

    [module/backup]
    type = custom/script
    exec = ~/.local/bin/depot due
    interval = 600

## With an AI agent

`depot guide` prints short instructions for any agent, and `depot guide
new-laptop` the steps for a move. Claude Code and Codex find the same text as a
skill, linked by `install.sh`. For others, add this line to their instructions
file, such as `AGENTS.md`:

    For my personal files, backups and system settings, run `depot guide` first.

`--json` on `status`, `find`, `ls` and `system diff` gives parsable output.
Exit codes:

| Code | Meaning |
|---|---|
| 0 | done |
| 1 | failed |
| 2 | wrong usage |
| 3 | backed up, but without some files that could not be read |
| 4 | locked, wrong passphrase, or the user did not approve |
| 5 | needs confirmation: show the output, repeat with `--yes` if agreed |

## System changes

Recorded at every backup by comparing `/etc` and `/usr` with pacman's own
records. Files that only root can read, such as sudo rules, need your login
password: `backup` asks for it at the start, only if they are new or have
changed since they were last saved. Without it, the backup goes on and keeps the
earlier copy. A file changed in place inside a protected folder goes unnoticed
until something else in it changes. `/var` and the contents of `/opt` are not
recorded. Folders outside home listed as `extra` in the settings, such as Steam
saves, are copied to `~/.local/share/depot/extra` first.

`system apply` works in dependency order: repositories, scripts and pacman
hooks, packages, paru, AUR packages, configuration files, services, shell and
groups, then folders and saves. If installing all packages at once fails, it
tries them one by one and goes on without those that fail.

- It does not upgrade the system. Arch does not support partial upgrades, so on
  a system that is not up to date, add `--upgrade` or run `pacman -Syu` first.
- Settings of a package are written only once that package is installed, since
  `pacman` refuses to install over files it does not know.
- Links that enable a network service are left to you: two network managers at
  once break the network.
- `system apply ITEM...` applies only those items, including ones it would
  otherwise leave to you, such as PAM files.

## Files

- `docs/new-laptop.md`: moving to another laptop
- `docs/recovery.md`: recovery kit, key renewal, emergencies
- `rules/exclude.txt`: what is not backed up; add your own rules in
  `~/.config/depot/exclude.txt`, or folders in `names_only` in `config.toml` to
  keep a list of what was in them
- `rules/system.txt`: which system files are shared, risky or hardware-specific

## Licence

Apache License 2.0, see `LICENSE`.
