#!/bin/sh
# Install or update: command and agent skill. Then run 'depot init'.
# Copies depot to ~/.local/lib/depot, so that this folder can be deleted.
# With --link, the command uses this folder instead, to work on depot itself.
set -eu
cd "$(dirname "$0")"

case "${1:-}" in
    --link) app=$PWD ;;
    "")
        app=$HOME/.local/lib/depot
        if [ -e "$app" ] && [ ! -e "$app/bin/depot" ]; then
            echo "$app exists and is not depot; nothing was changed" >&2
            exit 1
        fi
        rm -rf "$app.new"
        mkdir -p "$app.new"
        cp -R bin contrib docs rules src LICENSE README.md "$app.new/"
        find "$app.new" -name __pycache__ -prune -exec rm -rf {} +
        rm -rf "$app"
        mv "$app.new" "$app"
        ;;
    *) echo "usage: install.sh [--link]" >&2; exit 2 ;;
esac

mkdir -p "$HOME/.local/bin"
ln -sfn "$app/bin/depot" "$HOME/.local/bin/depot"
for agent in "$HOME/.claude" "$HOME/.codex"; do
    if [ -d "$agent" ]; then
        mkdir -p "$agent/skills"
        ln -sfn "$app/contrib/skill" "$agent/skills/depot"
    fi
done

python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null ||
    echo "Install Python 3.11 or newer first."
echo "depot is in $app"
if [ -e "${XDG_CONFIG_HOME:-$HOME/.config}/depot/config.toml" ]; then
    next="Already connected; to see the state:" command=status
else
    next="Next:" command=init
fi
case ":$PATH:" in
    *":$HOME/.local/bin:"*) echo "$next depot $command" ;;
    *) echo "$next ~/.local/bin/depot $command"
       echo "Add ~/.local/bin to PATH to type just 'depot'." ;;
esac
