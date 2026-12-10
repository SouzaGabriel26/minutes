#!/bin/bash
# Builds Minutes.app with the Command Line Tools (no Xcode needed) and installs
# it to ~/Applications. Runs from frontend/; the scripts and recordings/ live at the repo root.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"

APP="build/Minutes.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

swiftc -O -swift-version 5 -parse-as-library \
  -target arm64-apple-macos14.4 \
  Sources/*.swift \
  -o "$APP/Contents/MacOS/Minutes"

cp Info.plist "$APP/Contents/Info.plist"
# Meetings are saved inside this repo (git-ignored) so they're easy to browse.
/usr/libexec/PlistBuddy -c "Add :MinutesRecordingsFolder string $ROOT/recordings" "$APP/Contents/Info.plist"
cp Resources/AppIcon.icns "$APP/Contents/Resources/"
cp \
  "$ROOT/scripts/transcribe.sh" \
  "$ROOT/scripts/transcribe.py" \
  "$ROOT/scripts/aec.py" \
  "$ROOT/scripts/repair_wav.py" \
  "$ROOT/scripts/diarize.py" \
  "$ROOT/scripts/merge.py" \
  "$ROOT/scripts/summarize.sh" \
  "$ROOT/scripts/summary-prompt.md" \
  "$APP/Contents/Resources/"
chmod +x "$APP/Contents/Resources/"*.sh

codesign --force --sign - "$APP"

mkdir -p "$HOME/Applications"
rm -rf "$HOME/Applications/Minutes.app"
cp -R "$APP" "$HOME/Applications/Minutes.app"
echo "Installed ~/Applications/Minutes.app"
