# Recovery

## Kit

Keep these in KeePass, with a copy of the database on the phone and one in a
place that survives losing both devices. The backup contains the database too,
but cannot be opened without it.

- backup passphrase; the copy that depot saves on the laptop is not backed up
- `~/.config/depot/credentials` and `config.toml`, as attachments
- Scaleway login and 2FA recovery codes
- GPG and SSH private keys, as attachments:

      gpg --export-secret-keys --armor > gpg.asc
      gpg --export-ownertrust > trust.txt

  Attach both files and the key files from `~/.ssh`, then `shred -u` the two
  exports.

## Renewing the daily key

For the user, since agents must not read `credentials`. Keys last a year at
most. `depot status` and `depot due` warn 30 days ahead. Extend the key, using
the first value in `credentials`:

    scw iam api-key update ACCESS_KEY expires-at=2028-12-01T00:00:00Z

Then set `key_expires` in `config.toml`. An expired key loses no data: create a
new one for the IAM application `depot-laptop` in the Scaleway console, save it
in KeePass, and connect again. This asks for the new key and keeps the settings:

    depot disconnect
    depot init

## Locked repository

A lock left by a killed depot or a power cut is removed automatically. If depot
still says that the repository is locked and nothing else uses it, run
`depot restic unlock --remove-all`.

## Without depot: any computer or phone

Plain restic is enough to look things up and fetch files. Install it:

- Arch: `sudo pacman -S restic`
- Debian, Ubuntu: `sudo apt install restic`; Fedora: `sudo dnf install restic`
- Mac: `brew install restic`
- Android: `pkg install restic` in Termux, then `termux-setup-storage` to reach
  the phone's folders under `~/storage`
- anything else: a single program from
  <https://github.com/restic/restic/releases/latest>

Save `credentials` from KeePass into the current folder. In bash or zsh (type
`bash` first if the shell is fish), with the address from `config.toml`:

    set -a; . ./credentials; set +a
    export RESTIC_REPOSITORY=s3:https://s3.pl-waw.scw.cloud/BUCKET/laptop
    restic snapshots

Each command asks for the backup passphrase. Paths start at the home folder, so
`~/document` is `/document`:

    restic find -i '*invoice*'
    restic ls latest --tag home /document
    restic dump latest --tag home /document/a.pdf > a.pdf
    restic restore latest --tag home --target ~/rescue --include /document
    restic restore latest --tag home --target ~/rescue

On a phone, use `--target ~/storage/downloads` to see the files in other apps.

Offloaded folders are in the snapshots tagged `offload`, those given up in the
last year in the ones tagged `released`; use the snapshot's ID instead of
`latest --tag home`. restic writes straight to the target: after an
interruption, repeat the same command before using the files.

Afterwards delete `credentials`, also from the download folder. Never run
`restic forget` or `prune` from such a device.

### depot on other systems

    git clone https://github.com/Swarthe/depot && depot/install.sh

`depot init` says what does not work on the system it runs on, and depot skips
or refuses that. Only Arch Linux is tested. Everywhere it needs Python 3.11 and
restic 0.17. On a phone or a borrowed computer use only `find`, `ls` and
`pull`. Afterwards run `depot disconnect` and delete what it leaves: the files
you fetched, `~/.config/depot`, `~/.local/share/depot` and `~/.local/lib/depot`.

## Someone or something wiped the backup

Old versions stay for 90 days and the daily key cannot erase them. Stop running
depot, then copy the repository as it was before the damage:

    set -a; . ~/.config/depot/credentials; set +a
    export RCLONE_CONFIG_DEPOT_TYPE=s3
    export RCLONE_CONFIG_DEPOT_PROVIDER=Scaleway
    export RCLONE_CONFIG_DEPOT_ENV_AUTH=true
    export RCLONE_CONFIG_DEPOT_REGION=pl-waw
    export RCLONE_CONFIG_DEPOT_ENDPOINT=s3.pl-waw.scw.cloud
    rclone copy --s3-version-at 2027-01-31T12:00:00Z \
        depot:BUCKET/laptop /mnt/disk/rescued
    restic -r /mnt/disk/rescued check

## Lost or stolen laptop

1. In the Scaleway console, delete the API keys of `depot-laptop` and the
   laptop's `scw` key.
2. Create a new key for `depot-laptop` and put it into `credentials` in KeePass,
   since the saved one no longer works.
3. Follow `new-laptop.md`.
4. Revoke the GitHub login, SSH keys and API keys that were on it.
5. If its disk was not encrypted, or it was taken while running, the passphrase
   is known as well: run `depot restic key passwd`, then `depot unlock`.
