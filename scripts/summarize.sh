#!/bin/bash
# Asks Claude Code for a summary of a transcribed meeting: → summary.md
# Usage: summarize.sh <meeting-folder>
set -euo pipefail

DIR="$1"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

command -v claude >/dev/null || { echo "claude CLI not found — install Claude Code"; exit 1; }
cd "$DIR"
[ -f transcript.md ] || { echo "No transcript.md yet — transcribe first"; exit 1; }

echo "STATUS Summarizing with Claude"
{
  [ -f notes.md ] && cat notes.md
  echo
  cat transcript.md
} | claude -p "$(cat "$SCRIPT_DIR/summary-prompt.md")" > summary.md.tmp
mv summary.md.tmp summary.md
echo "STATUS Done"
