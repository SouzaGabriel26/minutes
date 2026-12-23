#!/bin/bash
# One-time setup: installs whisper.cpp, llama.cpp, ffmpeg, speech and uv, and downloads the models.
set -euo pipefail

brew list whisper-cpp >/dev/null 2>&1 || brew install whisper-cpp
brew list llama.cpp >/dev/null 2>&1 || brew install llama.cpp  # runs the search's embedding model
brew list ffmpeg >/dev/null 2>&1 || brew install ffmpeg
brew list speexdsp >/dev/null 2>&1 || brew install speexdsp  # echo cancellation
brew list speech >/dev/null 2>&1 || brew install speech      # tells the remote voices apart
brew list uv >/dev/null 2>&1 || command -v uv >/dev/null || brew install uv  # builds the backend copy the app runs

# speech downloads its models (~100 MB, in ~/Library/Caches) on first use.
# Fetch them now, on a few seconds of noise, so transcription doesn't have to.
# Best-effort: voice separation is optional, and a Hugging Face hiccup here must not
# stop the Whisper models below from downloading. A failed fetch retries at the next
# transcription, where a slow link can hit speech's timeout and leave a single "Them".
WARMUP=$(mktemp -d)
/usr/bin/python3 -I - "$WARMUP/noise.wav" <<'EOF'
import random, struct, sys, wave
with wave.open(sys.argv[1], "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
    w.writeframes(b"".join(struct.pack("<h", random.randint(-3000, 3000)) for _ in range(16000 * 5)))
EOF
if ! { speech diarize --engine community1 --json "$WARMUP/noise.wav" >/dev/null &&
       speech embed-speaker --engine mlx --json "$WARMUP/noise.wav" >/dev/null; }; then
  echo "speech's models didn't download; voice separation will try again when transcribing" >&2
fi
rm -rf "$WARMUP"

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
# ~310 MB, multilingual: turns meetings and questions into vectors, for search. The same
# file name is in backend/src/minutes/adapters/llama_server.py.
download embeddinggemma-2-Q8_0.gguf https://huggingface.co/unsloth/embeddinggemma-2-GGUF/resolve/main/embeddinggemma-2-Q8_0.gguf

echo "Models ready in $MODELS"
