# New Arch laptop

Needs the recovery kit from `recovery.md`. The old laptop is optional.

Agents: add `--headless` to `init`, `unlock`, `system save` and `system apply`,
and call `~/.local/bin/depot` if `depot` is not found. Leave to the user what
only they can do: step 1, saving the kit, typing into windows, logging out, and
testing logins. Tell them before each window opens. Where no window can open,
such as on a console, they run that command themselves.

## 0. Old laptop, last time

    depot unlock --hours 24
    depot system save --root
    depot backup
    depot status --skipped

The last command lists large items that are not in the backup. Go through them,
and through these, which the rules leave out whatever their size: messages of
Signal and Telegram, container volumes, and folders with a `.nobackup` file.
Signing in again does not bring back Signal's history: move it with Signal's own
transfer or backup. Copy anything else you need to a disk.

Then stop working on it. Whatever changes there later is not in the backup, and
`pull --delete` on the new laptop would treat it as outdated.

If the old laptop is already gone, start from the last backup.

## 1. Install

Install Arch with LUKS, a user and network. Choose a hostname that differs
from the old one, since system records are stored by hostname.

    sudo pacman -S --needed git python rsync keepassxc

## 2. Connect

    git clone https://github.com/Swarthe/depot /tmp/depot
    /tmp/depot/install.sh
    export PATH=~/.local/bin:$PATH      # fish: fish_add_path ~/.local/bin

Save `config.toml` and `credentials` from the password manager into a folder,
such as `~/kit`:

    depot init --from ~/kit
    rm -r ~/kit

`init` installs restic, checks the address, asks for the passphrase and takes
over your own rules from the backup. Without `--from` it asks for the address
and the storage key.

## 3. System record

    depot pull ~/.local/share/depot

## 4. System, before your files

Programs, services and folders should exist before the settings that use them.

    depot system diff
    depot system apply --upgrade

`apply` shows its plan, asks for your login password once, works in dependency
order and can be repeated. It enables `[multilib]` for Steam, installs packages,
builds `paru`, copies files in `/etc` and `/usr/local`, sets the login shell and
groups, and creates `/opt/steam`. Replaced files are kept in
`~/.local/share/depot/replaced`.

`--upgrade` runs `pacman -Syu` first. Without it, downloads can be missing or
libraries mismatched, unless the system is already up to date.

What it lists under "needs you" is not touched:

- PAM, sudo, boot, `pacman.conf`, sleep settings and links that enable a
  network service. Enable only one network manager. Keep a root shell
  open and test a login in another terminal before closing it. Check sudo
  files with `visudo -c`.
- changed files outside `/etc` that belong to a package, since versions may
  differ. Those in `/etc` are replaced once the package is installed; compare
  with `~/.local/share/depot/replaced` if a program misbehaves
- files that mention the old laptop's name or user
- packages, services and groups that do not exist here, and things that exist
  only here
- game saves whose game has not been started here yet

Apply any of these on purpose by naming it, e.g.
`depot system apply /etc/pam.d/i3lock`.

Hardware-specific items (display, GPU, ASUS, kernel, disks) are only counted.
To silence anything else that belongs to one laptop:

    depot system ignore /etc/some/file
    depot system ignore 'package:some-driver*'

The record is in `~/.local/share/depot/system/OLD-HOSTNAME`. `models.txt` lists
AI models to download again, and `opt.txt` what was in `/opt`.

## 5. Files

Run `depot unlock --hours 24` again if needed, then log out of the desktop and
work from a console, so that running programs do not overwrite their restored
settings.

Everything, if it fits:

    depot pull --delete

Or only some folders, keeping the rest remotely for good:

    depot pull ~/.config
    depot pull ~/.local
    depot pull ~/document
    depot offload --remote ~/video
    depot master

The first `depot backup` then lists everything else missing here and asks before
recording it as deleted. Do not confirm unless the list is right.

`pull` without `--delete` keeps local files that are newer, such as default
settings that programs created on this laptop. For settings, use
`depot pull --delete ~/.config`; what it replaces goes to depot's trash.

With the old laptop nearby, `rsync -a` over the local network is faster. Leave
out `~/.config/depot`, `~/.local/state/depot`, `~/.local/share/depot` and
`~/.cache`. Run `depot pull --delete` afterwards; it fetches only the
differences. Files that are newer than the last backup go to depot's trash.

Offloaded folders stay remote until you `depot pull` them.

Steam saves wait until Steam has created the game's folder: start each game
once, close it, and run `depot system apply` with the path it lists. The new
save is kept aside. Steam Cloud already restores many of them.

## 6. Finish

- Sign in again where the backup leaves out the login, such as the browser,
  chat programs and AI agents.
- `chmod 700 ~/.ssh ~/.config/gnupg`, then test `ssh` and a signed commit.
- Open some documents, then `depot backup` and `depot check --read 5%`.

## 7. Old laptop

Wipe nothing before step 6 works and you have dealt with everything that step 0
says is not in the backup; run `depot status --skipped` there once more. Then
replace the API keys and logins that both laptops share, and erase the old disk.
If it was never encrypted, reinstall it with LUKS and overwrite it.
