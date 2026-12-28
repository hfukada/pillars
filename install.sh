#!/usr/bin/env bash
# Install the pillars skill for Claude Code. No API key, no CI: reviews run in
# your own Claude Code session as /pillars.
#
#   ./install.sh                 for you, in every repo   (~/.claude/skills/pillars)
#   ./install.sh --project [dir] for one repo's team      (<dir>/.claude/skills/pillars, a copy to commit)
#   ./install.sh --uninstall [--project [dir]]
#   ./install.sh --force ...     replace an existing install that this script did not make
#
# Run from a clone, it links to that clone (git pull updates it). Run without
# one (curl ... | bash), it clones to ~/.local/share/pillars first.
#
# Env: PILLARS_REPO (clone URL), PILLARS_REF (branch or tag, default main).
set -euo pipefail

repo=${PILLARS_REPO:-https://github.com/hfukada/pillars.git}
ref=${PILLARS_REF:-main}
mode=user project_dir=. uninstall=0 force=0

while [ $# -gt 0 ]; do
  case $1 in
    --project)   mode=project; if [ $# -gt 1 ] && [[ $2 != --* ]]; then project_dir=$2; shift; fi ;;
    --uninstall) uninstall=1 ;;
    --force)     force=1 ;;
    -h|--help)   sed -n '2,/^set -euo/{/^set -euo/d;s/^# \{0,1\}//;p}' "$0"; exit 0 ;;
    *)           echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
  shift
done

if [ "$mode" = project ]; then
  [ -d "$project_dir" ] || { echo "not a directory: $project_dir" >&2; exit 2; }
  dest=$(cd "$project_dir" && pwd)/.claude/skills/pillars
else
  dest=${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/pillars
fi

# This script's own directory, if it was run from a file (empty under curl | bash).
here=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
fi

# Only remove what is recognisably a pillars install, unless --force. A link is
# judged by what it points to. The skill's own source is never removed.
remove_dest() {
  [ -e "$dest" ] || [ -L "$dest" ] || return 0
  if [ ! -L "$dest" ] && [ -n "$here" ] && [ "$dest" = "$here/.claude/skills/pillars" ]; then
    echo "$dest is this clone's own copy of the skill, not an install; leaving it alone" >&2
    exit 1
  fi
  if [ "$force" != 1 ] && ! grep -qs '^name: pillars$' "$dest/SKILL.md"; then
    echo "$dest exists and does not look like a pillars install; use --force to replace it" >&2
    exit 1
  fi
  if [ -L "$dest" ]; then rm "$dest"; else rm -rf "$dest"; fi
}

if [ "$uninstall" = 1 ]; then
  if [ -e "$dest" ] || [ -L "$dest" ]; then remove_dest; echo "removed $dest"; else echo "nothing at $dest"; fi
  exit 0
fi

# Find the skill: next to this script if run from a clone, otherwise clone it.
if [ -n "$here" ] && [ -f "$here/.claude/skills/pillars/SKILL.md" ]; then
  src=$here/.claude/skills/pillars
else
  command -v git >/dev/null || { echo "git is required" >&2; exit 1; }
  clone=${XDG_DATA_HOME:-$HOME/.local/share}/pillars
  if [ -d "$clone/.git" ]; then
    git -C "$clone" fetch --quiet --depth 1 origin "$ref"
    git -C "$clone" checkout --quiet --detach FETCH_HEAD
  else
    mkdir -p "$(dirname "$clone")"
    git clone --quiet --depth 1 --branch "$ref" "$repo" "$clone"
  fi
  src=$clone/.claude/skills/pillars
  [ -f "$src/SKILL.md" ] || { echo "no skill found in $clone" >&2; exit 1; }
fi

if [ "$src" = "$dest" ]; then
  echo "already installed in this repo: $dest"
  exit 0
fi

remove_dest
mkdir -p "$(dirname "$dest")"
if [ "$mode" = project ]; then
  cp -R "$src" "$dest"           # a real copy, so the team repo can commit it
  rm -rf "$dest/__pycache__"     # local bytecode is not part of the skill
  echo "copied to $dest — commit it to share with the repo's contributors"
else
  ln -s "$src" "$dest"
  echo "linked $dest -> $src"
fi

command -v claude >/dev/null || echo "note: Claude Code (claude) is not on PATH; install it to use the skill"
command -v gh >/dev/null || echo "note: gh is not installed; /pillars <PR number> needs it (local diffs and ranges work without)"

cat <<'EOF'

Start a new Claude Code session, then:
  /pillars                  working tree vs main
  /pillars main..feature    a range
  /pillars 123              a GitHub PR
EOF
