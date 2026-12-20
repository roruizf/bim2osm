#!/usr/bin/env bash
# Install bim2osm: the command line tool, the agent skill and the workspace where projects live.
#
#   CLI:        `uv tool install` puts `bim2osm` on your PATH (Python 3.12, its own environment)
#   Skill:      ~/.claude/skills/bim2osm (Claude Code; OpenCode reads it too)
#               ~/.agents/skills/bim2osm (Codex; OpenCode reads it too)
#   Workspace:  ~/bim2osm-workspace (or --workspace <path>), recorded in ~/.config/bim2osm/config.yaml
#
# Requires uv (https://docs.astral.sh/uv/). Nothing is sent anywhere; client files stay in the workspace.
set -euo pipefail

usage() {
  cat <<'USAGE'
Usage: ./install.sh [options]

  (no option)          install the CLI, copy the skill, create the workspace
  --link               link the skill to this clone instead of copying it (for development: follows git pull)
                       and install the CLI in editable mode
  --workspace <path>   where projects live (default ~/bim2osm-workspace)
  --skill-only         only the skill (the CLI is already installed)
  --uninstall          remove the skill and the CLI (the workspace and its projects are never touched)
  -h, --help           this help
USAGE
}

MODE="copy"; WS=""; SKILL_ONLY=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --link) MODE="link" ;;
    --uninstall) MODE="uninstall" ;;
    --skill-only) SKILL_ONLY=1 ;;
    --workspace) [ "$#" -ge 2 ] || { echo "error: --workspace needs a path" >&2; exit 2; }; WS="$2"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "error: unknown option $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$REPO/skills/bim2osm"
DESTS=("$HOME/.claude/skills/bim2osm" "$HOME/.agents/skills/bim2osm")
[ -f "$SRC/SKILL.md" ] || { echo "error: $SRC/SKILL.md not found" >&2; exit 1; }

if [ "$MODE" = "uninstall" ]; then
  for d in "${DESTS[@]}"; do rm -rf "$d" && echo "removed $d"; done
  command -v uv >/dev/null && uv tool uninstall bim2osm 2>/dev/null && echo "removed the bim2osm CLI" || true
  echo "The workspace and its projects were not touched."
  exit 0
fi

if [ "$SKILL_ONLY" -eq 0 ]; then
  command -v uv >/dev/null || { echo "error: uv is required: https://docs.astral.sh/uv/getting-started/installation/" >&2; exit 1; }
  echo "Installing the bim2osm CLI (Python 3.12, first run downloads OpenStudio and EnergyPlus: a few minutes)…"
  if [ "$MODE" = "link" ]; then
    uv tool install --force --python 3.12 --editable "$REPO"
  else
    uv tool install --force --python 3.12 "$REPO"
  fi
fi

for d in "${DESTS[@]}"; do
  mkdir -p "$(dirname "$d")"
  if [ -e "$d" ] || [ -L "$d" ]; then echo "note: replacing the skill in $d"; fi
  rm -rf "$d"
  if [ "$MODE" = "link" ]; then
    ln -s "$SRC" "$d"
  else
    mkdir -p "$d"
    (cd "$SRC" && tar --exclude='__pycache__' -cf - .) | (cd "$d" && tar -xf -)
    cp "$REPO/docs/USAGE.md" "$d/references/usage.md"  # the command guide travels with a copied skill
  fi
  echo "skill: $d"
done

if command -v bim2osm >/dev/null; then
  bim2osm workspace init ${WS:+"$WS"}
else
  echo "note: bim2osm is not on PATH yet (uv tool dir: $(uv tool dir --bin 2>/dev/null || echo '?')); then run: bim2osm workspace init"
fi
echo
echo "Done. Restart your agent and try: \"/bim2osm new project from <path to an IFC>\"."
echo "Docs: docs/ in this repo (mkdocs serve), or the published site."
