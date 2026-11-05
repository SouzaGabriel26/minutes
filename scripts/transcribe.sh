#!/bin/bash
# Turns a recorded meeting folder into transcript.md and summary.md.
# Usage: process.sh <meeting-folder> [auto|pt|en]
# Lines starting with "STATUS " are shown in the app.
set -euo pipefail

DIR="$1"
LANGUAGE="${2:-auto}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MODELS="$HOME/Library/Application Support/Minutes/models"
MODEL="${MINUTES_WHISPER_MODEL:-$MODELS/ggml-large-v3-turbo-q5_0.bin}"
VAD_MODEL="$MODELS/ggml-silero-v5.1.2.bin"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

for tool in ffmpeg whisper-cli; do
  command -v "$tool" >/dev/null || { echo "Missing $tool — run setup.sh"; exit 1; }
done
[ -f "$MODEL" ] || { echo "Missing Whisper model $MODEL — run setup.sh"; exit 1; }

cd "$DIR"

echo "STATUS Converting audio"
shopt -s nullglob
# Raw captures are ~2 GB/hour; the 16 kHz mono copies are ~115 MB/hour each.
for f in audio/*.caf; do
  ffmpeg -nostdin -loglevel error -y -i "$f" -ac 1 -ar 16000 -c:a pcm_s16le "${f%.caf}.wav"
  rm "$f"
done

i=0
total=$(ls audio/*.wav | wc -l | tr -d ' ')
for w in audio/*.wav; do
  i=$((i + 1))
  echo "STATUS Transcribing ($i/$total)"
  whisper-cli -m "$MODEL" -l "$LANGUAGE" --vad -vm "$VAD_MODEL" -np -oj -of "${w%.wav}" -f "$w" >/dev/null
done

echo "STATUS Merging transcript"
/usr/bin/python3 -I "$SCRIPT_DIR/merge.py" "$DIR"

if ! command -v claude >/dev/null; then
  echo "STATUS Done (claude not found, skipped summary)"
  exit 0
fi

echo "STATUS Summarizing with Claude"
{
  cat notes.md
  echo
  cat transcript.md
} | claude -p "$(cat "$SCRIPT_DIR/summary-prompt.md")" > summary.md.tmp
mv summary.md.tmp summary.md

echo "STATUS Done"
