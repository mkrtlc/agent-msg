#!/bin/sh
# Links the command into ~/.local/bin and the skill into every Claude Code
# profile and Codex. Run again any time; `./install.sh --uninstall` removes the links.
set -eu

repo=$(cd "$(dirname "$0")" && pwd -P)
bin_dir="$HOME/.local/bin"

link() { # link SOURCE DESTINATION
  if [ -L "$2" ] && [ "$(readlink "$2")" = "$1" ]; then
    echo "ok       $2"
  elif [ -e "$2" ] || [ -L "$2" ]; then
    echo "skipped  $2 (something else is there; move it and run again)" >&2
    failed=1
  else
    ln -s "$1" "$2"
    echo "linked   $2"
  fi
}

unlink_ours() { # unlink_ours SOURCE DESTINATION
  if [ -L "$2" ] && [ "$(readlink "$2")" = "$1" ]; then
    rm "$2"
    echo "removed  $2"
  fi
}

action=link
[ "${1:-}" = "--uninstall" ] && action=unlink_ours
failed=0

mkdir -p "$bin_dir"
"$action" "$repo/bin/agent-msg" "$bin_dir/agent-msg"

for profile in "$HOME/.claude" "$HOME"/.claude-* "$HOME/.codex" "$HOME"/.codex-*; do
  [ -d "$profile" ] || continue
  # Profiles may share one skills folder through a symlink; linking twice is harmless.
  mkdir -p "$profile/skills"
  "$action" "$repo/skills/agent-msg" "$profile/skills/agent-msg"
done

if [ "$action" = link ]; then
  case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) echo "Add $bin_dir to your PATH, then open a new terminal." ;;
  esac
  echo "Restart open sessions so they load the skill."
fi
exit "$failed"
