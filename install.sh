#!/bin/sh
# Install or update: command, agent skill, reminder. Then run 'depot init'.
set -eu
cd "$(dirname "$0")"

mkdir -p "$HOME/.local/bin"
ln -sfn "$PWD/bin-depot" "$HOME/.local/bin/depot"
for agent in "$HOME/.claude" "$HOME/.codex"; do
    if [ -d "$agent" ]; then
        mkdir -p "$agent/skills"
        ln -sfn "$PWD/contrib/skill" "$agent/skills/depot"
    fi
done

if command -v systemctl >/dev/null; then
    units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    mkdir -p "$units"
    cp systemd/depot-remind.service systemd/depot-remind.timer "$units/"
    systemctl --user daemon-reload &&
        systemctl --user enable --now depot-remind.timer ||
        echo "no reminder: systemd is not running for this user"
fi

command -v python3 >/dev/null || echo "Install Python 3.11 or newer first."
case ":$PATH:" in
    *":$HOME/.local/bin:"*) echo "Next: depot init" ;;
    *) echo "Next: ~/.local/bin/depot init"
       echo "Add ~/.local/bin to PATH to type just 'depot'." ;;
esac
