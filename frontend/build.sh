#!/bin/bash
# Builds Minutes.app with the Command Line Tools (no Xcode needed) and installs
# it to ~/Applications, with the pinned copy of the backend its jobs run.
# Runs from frontend/; backend/, scripts/ and recordings/ live at the repo root.
#
# The app runs `minutes transcribe|transcribe-ahead|summarize|enrich|index|prepare|serve` from a copy
# of backend/, taken from the committed HEAD, never from the live checkout: ROADMAP Decision Log, #21.
# Set MINUTES_ALLOW_BRANCH=1 to build from a branch other than main on purpose.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"

INSTALLED="$HOME/Applications/Minutes.app"
PIPELINES="$HOME/Library/Application Support/Minutes/pipeline"
# What the pinned copy holds: the backend, and the prompt `minutes summarize` reads.
SOURCES=(backend scripts/summary-prompt.md)
# Written last, once the copy's venv works; a folder without it is rebuilt from empty.
READY=".minutes-ready"

# 1. Refuse what the copy would not contain, or contain by accident.
if [ -n "$(git -C "$ROOT" status --porcelain -- "${SOURCES[@]}")" ]; then
  echo "Commit or stash the changes in backend/ or scripts/summary-prompt.md first: the app runs the committed HEAD." >&2
  git -C "$ROOT" status --short -- "${SOURCES[@]}" >&2
  exit 1
fi
BRANCH="$(git -C "$ROOT" symbolic-ref --quiet --short HEAD || echo "a detached HEAD")"
if [ "$BRANCH" != main ] && [ "${MINUTES_ALLOW_BRANCH:-0}" != 1 ]; then
  echo "On $BRANCH, not main. The app would run this branch's backend on real meetings;" >&2
  echo "set MINUTES_ALLOW_BRANCH=1 to do that on purpose." >&2
  exit 1
fi
command -v uv >/dev/null || { echo "uv is required (brew install uv)" >&2; exit 1; }
COMMIT="$(git -C "$ROOT" rev-parse --short=12 HEAD)"
PIPELINE="$PIPELINES/$COMMIT"

# 2. The pinned copy, one folder per commit, so a rebuild never swaps code under a
# running job. The venv records absolute paths, so it is made at its final path.
# The entrypoint the app starts, and the prompt it must find from there.
works() {
  "$PIPELINE/backend/.venv/bin/minutes" --help >/dev/null 2>&1 &&
    "$PIPELINE/backend/.venv/bin/python" -I -c \
      "import sys; from minutes.summary.cli import DEFAULT_PROMPT as p; sys.exit(0 if p.is_file() else 1)"
}
# A ready copy is checked again: removing uv's managed Python breaks its venv.
if [ -f "$PIPELINE/$READY" ] && ! works; then
  echo "The backend copy for $COMMIT no longer runs; rebuilding it"
  rm -f "$PIPELINE/$READY"
fi
if [ ! -f "$PIPELINE/$READY" ]; then
  echo "Building the backend copy for $COMMIT"
  rm -rf "$PIPELINE"
  mkdir -p "$PIPELINE"
  git -C "$ROOT" archive --format=tar HEAD -- "${SOURCES[@]}" | tar -x -C "$PIPELINE"
  # The venv goes to backend/.venv whatever the caller's environment says. Editable,
  # because `minutes summarize` finds scripts/summary-prompt.md from its source file.
  # --locked: uv.lock is the only source of versions. --managed-python: uv's own
  # Python (the minor version in backend/.python-version), not one `brew upgrade` removes.
  (cd "$PIPELINE/backend" &&
    env -u VIRTUAL_ENV -u UV_NO_EDITABLE -u UV_PYTHON UV_PROJECT_ENVIRONMENT="$PIPELINE/backend/.venv" \
      uv sync --locked --no-dev --managed-python)
  works || { echo "The backend copy in $PIPELINE does not run, or cannot find scripts/summary-prompt.md" >&2; exit 1; }
  touch "$PIPELINE/$READY"
fi

# 3. The app.
APP="build/Minutes.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

swiftc -O -swift-version 5 -parse-as-library \
  -target arm64-apple-macos14.4 \
  Sources/*.swift \
  -o "$APP/Contents/MacOS/Minutes"

PLIST="$APP/Contents/Info.plist"
cp Info.plist "$PLIST"
# Both paths may hold spaces ("Application Support"), so they go in as their own
# arguments (plutil), never inside a PlistBuddy command string, and are read back.
set_path() {
  plutil -insert "$1" -string "$2" "$PLIST"
  [ "$(plutil -extract "$1" raw -o - "$PLIST")" = "$2" ] || { echo "$1 was not written to Info.plist" >&2; exit 1; }
}
# Meetings are saved inside this repo (git-ignored) so they're easy to browse.
set_path MinutesRecordingsFolder "$ROOT/recordings"
set_path MinutesPipelineFolder "$PIPELINE"
cp Resources/AppIcon.icns "$APP/Contents/Resources/"

codesign --force --sign - "$APP"

# 4. Install. A running app keeps the copy it read at launch until it is relaunched,
# so the one the installed app points to survives the cleanup below.
PREVIOUS=""
if [ -f "$INSTALLED/Contents/Info.plist" ]; then
  PREVIOUS="$(plutil -extract MinutesPipelineFolder raw -o - "$INSTALLED/Contents/Info.plist" 2>/dev/null || true)"
fi
mkdir -p "$HOME/Applications"
rm -rf "$INSTALLED"
cp -R "$APP" "$INSTALLED"
echo "Installed ~/Applications/Minutes.app (backend $COMMIT)"

# 5. Remove older copies: not this build's, not the previous app's, and none a job
# is running from (its path is on the job's command line). Not while Minutes runs:
# after two builds without a relaunch, it would point at a copy neither of those
# names, and it could start a job between the check and the removal.
if pgrep -x Minutes >/dev/null; then
  echo "Minutes is running: older backend copies are removed by the next build"
  exit 0
fi
for old in "$PIPELINES"/*/; do
  old="${old%/}"
  [ -d "$old" ] || continue
  if [ "$old" = "$PIPELINE" ] || [ "$old" = "$PREVIOUS" ]; then continue; fi
  if pgrep -f -- "$old/" >/dev/null; then
    echo "Kept $old: a job is running from it"
    continue
  fi
  rm -rf "$old"
done
