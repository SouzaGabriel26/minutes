"""Tells the remote voices apart: who on the system-audio channel spoke when.

The "them" channel mixes everyone on the other side of the call. For each
audio/them.<offset-ms>.wav that has speech:

1. `speech diarize --engine community1` (pyannote Community-1 on Core ML) splits
   the file into turns by local speaker. One 5-minute file at a time keeps the
   peak memory near 550 MB, however long the meeting: diarizing a whole 2-hour
   meeting at once peaked at 4.5 GB.
2. `speech embed-speaker` turns each local speaker's longest turns into a
   voice embedding (WeSpeaker, 256 numbers).
3. Embeddings are clustered across files, so the same voice gets the same
   number in every file.

Output: audio/speakers/turns.json, [{"start": ms, "end": ms, "speaker": n}] on
the meeting timeline, which merge.py uses to label "Them" lines. Each file's
diarization and embeddings are cached in audio/speakers/them.<offset-ms>.json,
so a cancelled run resumes where it stopped. The folder lives outside the
audio/*.json and audio/*.wav globs that the other scripts use.

Without the `speech` tool (setup.sh installs it), this prints a note and exits 0,
and the transcript keeps a single "Them". `speech` also needs the network every
time it starts, even with its models cached: offline it retries for ~2 minutes
and fails, so the first such failure ends the step for the whole meeting.

Usage: diarize.py <meeting-folder>
"""

import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

NICE = ["nice", "-n", "10"]
DIARIZE = ["speech", "diarize", "--engine", "community1", "--json"]  # the default engine got 48% DER on our test meeting, Community-1 9%
EMBED = ["speech", "embed-speaker", "--engine", "mlx", "--json"]
EMBED_SECONDS = 30.0       # speech per (file, speaker) fed to the embedding model; longest turns first
MIN_EMBED_SECONDS = 2.0    # less gives a noisy embedding: such a speaker joins the closest voice instead
# Cosine similarity above which two files' speakers are merged into one voice.
# Measured: the same person across files 0.84–0.99; different people up to 0.61
# (synthetic voices from one TTS engine) and below 0.1 on a real call.
SAME_VOICE = 0.7
# A 5-minute file diarizes in ~20 s; offline, speech gives up after ~2 min of retries.
TIMEOUT_SECONDS = 300


# What one unreadable or odd file can raise: a short or damaged WAV header, a
# turn past the end of the file, unexpected JSON from speech. That file loses its
# labels; the others still get theirs.
FILE_ERRORS = (ValueError, KeyError, TypeError, EOFError, OSError, wave.Error)


class Unavailable(Exception):
    """speech can't run at all (no network, stalled): no point trying the next file."""


def status(text):
    print(f"STATUS {text}", flush=True)


def offset_ms(path):
    return int(path.name.split(".")[1])


def run_json(command):
    """speech prints progress lines on stdout before the JSON."""
    try:
        done = subprocess.run(NICE + command, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise Unavailable(f"no answer after {TIMEOUT_SECONDS} s")
    if done.returncode != 0:
        detail = (done.stderr + done.stdout).strip()
        if "download" in detail.lower():
            # failedToDownload: speech checks Hugging Face at every start.
            raise Unavailable("it needs the network to start")
        raise ValueError(detail.splitlines()[-1] if detail else f"exit {done.returncode}")
    out = done.stdout
    start = 0 if out.startswith("{") else out.find("\n{") + 1
    if start == 0 and not out.startswith("{"):
        raise ValueError("no JSON in speech output")
    return json.loads(out[start:])


def write_atomic(path, data):
    # Cancel can kill this script mid-write; a half-written cache would be read back as valid.
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(temp, path)


def has_speech(wav):
    """Whisper found words in this file (transcribe.py runs first). Skips the
    silent stretches, which cost ~20 s each to diarize for nothing."""
    result = wav.with_suffix(".json")
    if not result.exists():
        return True
    data = json.loads(result.read_text(encoding="utf-8", errors="replace"))
    return bool(data.get("transcription"))


def normalized(vector):
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def embed(wav, turns, work):
    """One embedding per local speaker, from up to EMBED_SECONDS of its longest turns."""
    by_speaker = {}
    for t in turns:
        by_speaker.setdefault(str(t["speaker"]), []).append(t)
    embeddings, seconds = {}, {}
    with wave.open(str(wav)) as source:
        rate = source.getframerate()
        params = source.getparams()
        for speaker, own in by_speaker.items():
            seconds[speaker] = sum(t["end"] - t["start"] for t in own)
            if seconds[speaker] < MIN_EMBED_SECONDS:
                continue
            picked, total = [], 0.0
            for t in sorted(own, key=lambda t: t["start"] - t["end"]):
                if total >= EMBED_SECONDS:
                    break
                picked.append(t)
                total += t["end"] - t["start"]
            sample = work / f"{wav.stem}.{speaker}.wav"
            with wave.open(str(sample), "wb") as out:
                out.setparams(params)
                for t in sorted(picked, key=lambda t: t["start"]):
                    # The diarizer's last turn can end a few frames past the file.
                    source.setpos(min(int(t["start"] * rate), source.getnframes()))
                    out.writeframes(source.readframes(int((t["end"] - t["start"]) * rate)))
            try:
                embeddings[speaker] = normalized(run_json(EMBED + [str(sample)])["embedding"])
            except FILE_ERRORS as error:
                print(f"{wav.name}: no embedding for speaker {speaker} ({error})", flush=True)
    return embeddings, seconds


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


def centroid(members, items):
    """Average of the members' embeddings, weighted by how long each one spoke."""
    total = [0.0] * len(items[members[0]]["embedding"])
    for i in members:
        weight = items[i]["seconds"]
        for k, x in enumerate(items[i]["embedding"]):
            total[k] += x * weight
    return normalized(total)


def link(items):
    """Centroid-linkage clustering of (file, local speaker) items. Two speakers of
    the same file stay apart: the diarizer already said they are different people."""
    clusters = [[i] for i, item in enumerate(items) if item["embedding"]]
    while len(clusters) > 1:
        centroids = [centroid(c, items) for c in clusters]
        files = [{items[i]["file"] for i in c} for c in clusters]
        best, pair = -2.0, None
        for a in range(len(clusters)):
            for b in range(a + 1, len(clusters)):
                if files[a] & files[b]:
                    continue
                similarity = cosine(centroids[a], centroids[b])
                if similarity > best:
                    best, pair = similarity, (a, b)
        if pair is None or best < SAME_VOICE:
            break
        a, b = pair
        clusters[a] += clusters.pop(b)
    voice = {}
    for n, members in enumerate(clusters):
        for i in members:
            voice[i] = n
    # A speaker with too little speech for an embedding can only be placed when
    # exactly one voice is not already speaking in the same file. Otherwise it
    # stays unknown (None), and merge.py labels its lines plain "Them". This is a
    # guess: a brand-new person's short interjection can take that free number.
    for i, item in enumerate(items):
        if i in voice:
            continue
        taken = {voice[j] for j, other in enumerate(items) if j in voice and other["file"] == item["file"]}
        options = [n for n in range(len(clusters)) if n not in taken]
        voice[i] = options[0] if len(options) == 1 else None
    return voice


def main(meeting):
    audio = Path(meeting, "audio")
    if not shutil.which("speech"):
        print("speech is not installed (run setup.sh): the other side stays a single \"Them\"", flush=True)
        return
    wavs = sorted(audio.glob("them.*.wav"), key=offset_ms)
    cache = audio / "speakers"
    cache.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="minutes-diarize-"))
    try:
        items, turns = [], []
        for i, wav in enumerate(wavs, 1):
            cached = cache / f"{wav.stem}.json"
            if cached.exists():
                result = json.loads(cached.read_text(encoding="utf-8"))
            else:
                try:
                    with wave.open(str(wav)) as w:
                        long_enough = w.getnframes() >= w.getframerate()
                    speaks = long_enough and has_speech(wav)
                except FILE_ERRORS as error:
                    print(f"{wav.name}: unreadable ({error!r})", flush=True)
                    continue
                # Not cached: a later Transcribe Again (another language) may find speech here.
                if not speaks:
                    continue
                status(f"Separating voices ({i}/{len(wavs)})")
                try:
                    result = {"turns": run_json(DIARIZE + [str(wav)])["segments"]}
                    result["embeddings"], result["seconds"] = embed(wav, result["turns"], work)
                except Unavailable as error:
                    # The files already done keep their labels; the rest stay "Them".
                    print(f"Voice separation stopped: speech can't run ({error})", flush=True)
                    break
                except FILE_ERRORS as error:
                    # One bad file only loses its labels; its lines stay "Them".
                    print(f"{wav.name}: diarization failed ({error})", flush=True)
                    continue
                write_atomic(cached, result)
            base = offset_ms(wav)
            local = {}
            for speaker, seconds in result["seconds"].items():
                local[speaker] = len(items)
                items.append({"file": wav.stem, "embedding": result["embeddings"].get(speaker),
                              "seconds": seconds})
            for t in result["turns"]:
                turns.append((base + int(t["start"] * 1000), base + int(t["end"] * 1000), local[str(t["speaker"])]))

        voice = link(items)
        output = [{"start": s, "end": e, "speaker": voice[i]} for s, e, i in sorted(turns)]
        write_atomic(cache / "turns.json", output)
        voices = {v for v in voice.values() if v is not None}
        print(f"{len(items)} speakers across {len(wavs)} files linked into {len(voices)} voices", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    # Cancel sends SIGTERM to the job's process group; SystemExit runs the finally block.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    main(sys.argv[1])
