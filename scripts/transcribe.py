"""Transcribes every audio/<speaker>.<offset-ms>.wav in a meeting folder.

whisper.cpp's built-in --vad glues speech from both sides of a long silence into
one segment with a wrong timestamp, so instead:

1. Silero VAD (whisper-vad-speech-segments) finds where people speak.
2. Nearby speech is grouped into clips of up to ~30 s and sliced out.
3. One whisper-cli run transcribes all clips (the model loads once).
4. Each clip's segments are shifted back to meeting time and saved as
   audio/<speaker>.<offset-ms>.json for merge.py.

Usage: transcribe.py <meeting-folder> <auto|pt|en|...>
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

MODELS = Path.home() / "Library/Application Support/Minutes/models"
MODEL = Path(os.environ.get("MINUTES_WHISPER_MODEL", MODELS / "ggml-large-v3-turbo-q5_0.bin"))
VAD_MODEL = MODELS / "ggml-silero-v5.1.2.bin"
JOIN_GAP_MS = 6000     # pauses shorter than this stay inside one clip (each clip costs a full 30 s Whisper pass)
MAX_CLIP_MS = 28_000   # stay under Whisper's 30 s window
PAD_MS = 200
LANGUAGE_SAMPLE_MS = 30_000
NICE = ["nice", "-n", "10"]
WHISPER = ["whisper-cli", "-m", str(MODEL), "-t", "4", "-mc", "0", "-np"]


def status(text):
    print(f"STATUS {text}", flush=True)


def speech_regions(wav):
    """[(start_ms, end_ms)] where Silero hears speech."""
    out = subprocess.run(NICE + ["whisper-vad-speech-segments", "-vm", str(VAD_MODEL), "-f", str(wav)],
                         capture_output=True, text=True, check=True).stdout
    # Values are in centiseconds.
    return [(int(float(a) * 10), int(float(b) * 10))
            for a, b in re.findall(r"start = ([\d.]+), end = ([\d.]+)", out)]


def group_into_clips(regions, duration_ms):
    clips = []
    for start, end in regions:
        if clips and start - clips[-1][1] <= JOIN_GAP_MS and end - clips[-1][0] <= MAX_CLIP_MS:
            clips[-1][1] = end
        else:
            clips.append([start, end])
    return [(max(0, s - PAD_MS), min(duration_ms, e + PAD_MS)) for s, e in clips]


def slice_clips(wav, clips, out_dir):
    paths = []
    with wave.open(str(wav)) as source:
        rate = source.getframerate()
        params = source.getparams()
        for i, (start, end) in enumerate(clips):
            source.setpos(start * rate // 1000)
            frames = source.readframes((end - start) * rate // 1000)
            path = out_dir / f"clip{i:05d}.wav"
            with wave.open(str(path), "wb") as clip:
                clip.setparams(params)
                clip.writeframes(frames)
            paths.append(path)
    return paths


def detect_language(clip_paths, clips, out_dir):
    """Whisper guesses the language per file, and short clips like "yeah" get it
    wrong, so detect it once per channel on ~30 s of speech."""
    sample = out_dir / "language-sample.wav"
    total = 0
    with wave.open(str(sample), "wb") as out:
        for path, (start, end) in sorted(zip(clip_paths, clips), key=lambda c: c[1][0] - c[1][1]):
            with wave.open(str(path)) as clip:
                if total == 0:
                    out.setparams(clip.getparams())
                out.writeframes(clip.readframes(clip.getnframes()))
            total += end - start
            if total >= LANGUAGE_SAMPLE_MS:
                break
    result = subprocess.run(NICE + WHISPER + ["-l", "auto", "-dl", "-f", str(sample)],
                            capture_output=True, text=True)
    match = re.search(r"auto-detected language: (\w+)", result.stdout + result.stderr)
    return match.group(1) if match else "auto"


def transcribe_channel(wav, language, work):
    speaker, offset = wav.stem.split(".", 1)
    with wave.open(str(wav)) as w:
        duration_ms = w.getnframes() * 1000 // w.getframerate()
    clips = group_into_clips(speech_regions(wav), duration_ms)

    segments = []
    if clips:
        clip_paths = slice_clips(wav, clips, work)
        if language == "auto":
            language = detect_language(clip_paths, clips, work)
        command = NICE + WHISPER + ["-l", language, "-oj"]
        for path in clip_paths:
            command += ["-f", str(path)]
        subprocess.run(command, capture_output=True, text=True, check=True)

        for path, (clip_start, _) in zip(clip_paths, clips):
            result = json.loads(Path(f"{path}.json").read_text(encoding="utf-8", errors="replace"))
            for item in result.get("transcription", []):
                segments.append({
                    "offsets": {"from": clip_start + item["offsets"]["from"],
                                "to": clip_start + item["offsets"]["to"]},
                    "text": item["text"],
                })

    Path(wav.with_suffix(".json")).write_text(
        json.dumps({"language": language, "transcription": segments}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return speaker, len(clips), len(segments)


def main(meeting, language):
    wavs = sorted(Path(meeting, "audio").glob("*.wav"))
    if not wavs:
        sys.exit("No audio found in audio/")
    for i, wav in enumerate(wavs, 1):
        status(f"Transcribing ({i}/{len(wavs)})")
        work = Path(tempfile.mkdtemp(prefix="minutes-"))
        try:
            speaker, clips, segments = transcribe_channel(wav, language, work)
            print(f"{wav.name}: {clips} speech clips, {segments} segments", flush=True)
        finally:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    # Cancel in the app sends SIGTERM to the job's process group. Leaving through
    # SystemExit runs the finally blocks, which delete the temporary clips.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "auto")
