"""Transcribes every audio/<speaker>.<offset-ms>.wav in a meeting folder.

whisper.cpp's built-in --vad glues speech from both sides of a long silence into
one segment with a wrong timestamp, so instead:

1. Silero VAD (whisper-vad-speech-segments) finds where people speak.
2. Nearby speech is grouped into clips of up to ~30 s and sliced out.
3. One whisper-cli run per language transcribes the clips of every file (the
   app splits recordings into ~5 min files; loading the model for each one
   would add seconds per file).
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
WHISPER_BATCH = 400    # clips per whisper-cli run: keeps the command line far below macOS's 1 MB ARG_MAX
NICE = ["nice", "-n", "10"]
WHISPER = ["whisper-cli", "-m", str(MODEL), "-t", "4", "-mc", "0"]
QUIET = ["-np"]  # no progress/log prints; not for language detection, whose result is one of those prints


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


def find_clips(wav, work):
    """Silero VAD + slicing for one file. Clips go to their own folder in work."""
    with wave.open(str(wav)) as w:
        duration_ms = w.getnframes() * 1000 // w.getframerate()
    # A file closed right after it started (Stop just after a 5-minute cut)
    # has no audio, and the VAD tool exits with an error on it.
    clips = group_into_clips(speech_regions(wav), duration_ms) if duration_ms else []
    out = work / wav.stem
    out.mkdir()
    return clips, slice_clips(wav, clips, out) if clips else []


def run_whisper(language, clip_paths):
    for i in range(0, len(clip_paths), WHISPER_BATCH):
        command = NICE + WHISPER + QUIET + ["-l", language, "-oj"]
        for path in clip_paths[i:i + WHISPER_BATCH]:
            command += ["-f", str(path)]
        subprocess.run(command, capture_output=True, text=True, check=True)


def write_segments(wav, language, clips, clip_paths):
    segments = []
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
    return len(segments)


def main(meeting, language):
    wavs = sorted(Path(meeting, "audio").glob("*.wav"),
                  key=lambda p: (p.stem.split(".", 1)[0], int(p.stem.split(".", 1)[1])))
    if not wavs:
        sys.exit("No audio found in audio/")
    work = Path(tempfile.mkdtemp(prefix="minutes-"))
    try:
        files = []
        for i, wav in enumerate(wavs, 1):
            status(f"Finding speech ({i}/{len(wavs)})")
            clips, paths = find_clips(wav, work)
            files.append((wav, wav.stem.split(".", 1)[0], clips, paths))

        # Detect once per speaker, from its longest clips across all files, so the
        # 5-minute split neither repeats the work nor flips the language mid-meeting.
        languages = {}
        for speaker in sorted({f[1] for f in files}):
            clips = [c for f in files if f[1] == speaker for c in f[2]]
            paths = [p for f in files if f[1] == speaker for p in f[3]]
            languages[speaker] = language
            if language == "auto" and clips:
                status(f"Detecting language ({speaker})")
                languages[speaker] = detect_language(paths, clips, work)

        for lang in sorted(set(languages.values())):
            paths = [p for f in files if languages[f[1]] == lang for p in f[3]]
            if paths:
                status(f"Transcribing {len(paths)} speech clips")
                run_whisper(lang, paths)

        for wav, speaker, clips, paths in files:
            segments = write_segments(wav, languages[speaker], clips, paths)
            print(f"{wav.name}: {len(clips)} speech clips, {segments} segments, language {languages[speaker]}",
                  flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    # Cancel in the app sends SIGTERM to the job's process group. Leaving through
    # SystemExit runs the finally block, which deletes the temporary clips.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "auto")
