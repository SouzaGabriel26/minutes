#!/bin/bash
# One-time setup: installs whisper.cpp + ffmpeg and downloads the models.
set -euo pipefail

brew list whisper-cpp >/dev/null 2>&1 || brew install whisper-cpp
brew list ffmpeg >/dev/null 2>&1 || brew install ffmpeg
brew list speexdsp >/dev/null 2>&1 || brew install speexdsp  # echo cancellation

MODELS="$HOME/Library/Application Support/Minutes/models"
mkdir -p "$MODELS"
cd "$MODELS"

download() {
  if [ ! -f "$1" ]; then
    curl -fL --retry 3 -o "$1.part" "$2"
    mv "$1.part" "$1"
  fi
}
# ~550 MB, multilingual (Portuguese + English), fast on Apple Silicon via Metal.
download ggml-large-v3-turbo-q5_0.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin
# Voice activity detection: skips silence, which prevents Whisper hallucinations.
download ggml-silero-v5.1.2.bin https://huggingface.co/ggml-org/whisper-vad/resolve/main/ggml-silero-v5.1.2.bin

echo "Models ready in $MODELS"
