#!/bin/bash
# Transcribes a recorded meeting locally: audio/*.wav → transcript.md
# Usage: transcribe.sh <meeting-folder> [auto|pt|en]
# Lines starting with "STATUS " are shown in the app.
set -euo pipefail

DIR="$1"
LANGUAGE="${2:-auto}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MODELS="$HOME/Library/Application Support/Minutes/models"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

for tool in ffmpeg whisper-cli whisper-vad-speech-segments; do
  command -v "$tool" >/dev/null || { echo "Missing $tool — run setup.sh"; exit 1; }
done
[ -f "$MODELS/ggml-silero-v5.1.2.bin" ] || { echo "Missing Whisper models — run setup.sh"; exit 1; }

cd "$DIR"
shopt -s nullglob

# Meetings recorded by the first version saved raw .caf files.
for f in audio/*.caf; do
  echo "STATUS Converting audio"
  ffmpeg -nostdin -loglevel error -y -i "$f" -ac 1 -ar 16000 -c:a pcm_s16le "${f%.caf}.wav"
  rm "$f"
done

# A crash mid-recording leaves the open file declaring 0 frames; recover its audio.
/usr/bin/python3 -I "$SCRIPT_DIR/repair_wav.py" "$DIR"

# Without headphones the mic also hears the speakers; cancel that echo using
# the system audio as reference. Headset recordings come through untouched.
echo "STATUS Removing speaker echo"
/usr/bin/python3 -I "$SCRIPT_DIR/aec.py" "$DIR"

/usr/bin/python3 -I "$SCRIPT_DIR/transcribe.py" "$DIR" "$LANGUAGE"

# Tell the voices on the other side apart, so "Them" becomes Speaker 1, 2...
# After Whisper, so files without speech are skipped. A no-op without `speech`.
# Optional: if it breaks, the transcript still gets written with a single "Them".
/usr/bin/python3 -I "$SCRIPT_DIR/diarize.py" "$DIR" || echo "Voice separation failed; the other side stays \"Them\""

echo "STATUS Merging transcript"
/usr/bin/python3 -I "$SCRIPT_DIR/merge.py" "$DIR"

# Audio is only needed to transcribe. Once there's a transcript, delete it
# unless the app is set to keep it (Settings → Keep audio after transcribing).
if [ "${MINUTES_KEEP_AUDIO:-0}" != 1 ] && grep -q '^\*\*\[' transcript.md; then
  echo "STATUS Deleting audio"
  rm -f audio/*.wav audio/*.wav.broken
  rm -rf audio/original
  # Each file's voice embeddings are voiceprints; merge only needed turns.json.
  rm -f audio/speakers/them.*
fi
echo "STATUS Done"
