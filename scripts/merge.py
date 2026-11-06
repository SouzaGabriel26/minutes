"""Merges Whisper output for both channels into one timeline: transcript.md.

Files in <meeting>/audio are named <speaker>.<offset-ms>.json, where speaker is
"me" (microphone) or "them" (system audio) and offset is when that segment
started relative to the meeting start.
"""

import json
import os
import re
import sys
from pathlib import Path

SPEAKERS = {"me": "Me", "them": "Them"}
ECHO_WINDOW_MS = 2000
ECHO_SIMILARITY = 0.6
MERGE_GAP_MS = 2500
REPEAT_WINDOW_MS = 60_000


def load_segments(audio_dir):
    segments = []
    for path in sorted(audio_dir.glob("*.json")):
        speaker, offset = path.stem.split(".", 1)
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        for item in data.get("transcription", []):
            text = item["text"].strip()
            if not text or re.fullmatch(r"[\[\(].*[\]\)]", text):  # [Music], (silence), ...
                continue
            segments.append({
                "speaker": speaker,
                "start": int(offset) + item["offsets"]["from"],
                "end": int(offset) + item["offsets"]["to"],
                "text": text,
            })
    return segments


def words(text):
    return set(re.findall(r"\w+", text.lower()))


def is_echo(mine, theirs):
    """Without headphones the mic also hears the other people. Drop "Me"
    segments that repeat what system audio captured at the same moment."""
    a = words(mine["text"])
    for other in theirs:
        if other["start"] > mine["end"] + ECHO_WINDOW_MS:
            break
        if other["end"] < mine["start"] - ECHO_WINDOW_MS:
            continue
        b = words(other["text"])
        if a and b and len(a & b) / len(a) >= ECHO_SIMILARITY:
            return True
    return False


def drop_repeats(segments):
    """Whisper sometimes loops on noise ("So we're going to have to do that." x20).
    Keep only the first of identical lines from the same speaker within a minute."""
    kept, last_seen = [], {}
    for s in sorted(segments, key=lambda s: s["start"]):
        key = (s["speaker"], " ".join(sorted(words(s["text"]))))
        if key in last_seen and s["start"] - last_seen[key] < REPEAT_WINDOW_MS:
            continue
        last_seen[key] = s["start"]
        kept.append(s)
    return kept


def format_ms(ms):
    s = ms // 1000
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def main(meeting):
    meeting = Path(meeting)
    meta = json.loads((meeting / "meta.json").read_text())
    segments = load_segments(meeting / "audio")

    segments = drop_repeats(segments)
    theirs = sorted((s for s in segments if s["speaker"] == "them"), key=lambda s: s["start"])
    segments = [s for s in segments if s["speaker"] == "them" or not is_echo(s, theirs)]
    segments.sort(key=lambda s: s["start"])

    turns = []
    for s in segments:
        last = turns[-1] if turns else None
        if last and last["speaker"] == s["speaker"] and s["start"] - last["end"] <= MERGE_GAP_MS:
            last["text"] += " " + s["text"]
            last["end"] = s["end"]
        else:
            turns.append(dict(s))

    lines = [f"# Transcript — {meta['title']}", "", f"Started: {meta['startedAt']}", ""]
    for t in turns:
        lines.append(f"**[{format_ms(t['start'])}] {SPEAKERS[t['speaker']]}:** {t['text']}")
        lines.append("")
    # Cancel can stop this script mid-write, and any transcript.md counts as a
    # finished transcription in the app, so write it aside and rename.
    temp = meeting / ".transcript.md.tmp"
    temp.write_text("\n".join(lines), encoding="utf-8")
    os.replace(temp, meeting / "transcript.md")
    print(f"{len(turns)} turns written to transcript.md")


if __name__ == "__main__":
    main(sys.argv[1])
