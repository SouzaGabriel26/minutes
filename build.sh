#!/bin/bash
# Builds Minutes.app with the Command Line Tools (no Xcode needed) and installs
# it to ~/Applications.
set -euo pipefail
cd "$(dirname "$0")"

APP="build/Minutes.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

swiftc -O -swift-version 5 -parse-as-library \
  -target arm64-apple-macos14.4 \
  Sources/*.swift \
  -o "$APP/Contents/MacOS/Minutes"

cp Info.plist "$APP/Contents/Info.plist"
# Meetings are saved inside this repo (git-ignored) so they're easy to browse.
/usr/libexec/PlistBuddy -c "Add :MinutesRecordingsFolder string $PWD/recordings" "$APP/Contents/Info.plist"
cp Resources/AppIcon.icns "$APP/Contents/Resources/"
cp scripts/transcribe.sh scripts/transcribe.py scripts/aec.py scripts/repair_wav.py scripts/diarize.py scripts/merge.py scripts/summarize.sh scripts/summary-prompt.md "$APP/Contents/Resources/"
chmod +x "$APP/Contents/Resources/"*.sh

codesign --force --sign - "$APP"

mkdir -p "$HOME/Applications"
rm -rf "$HOME/Applications/Minutes.app"
cp -R "$APP" "$HOME/Applications/Minutes.app"
echo "Installed ~/Applications/Minutes.app"
