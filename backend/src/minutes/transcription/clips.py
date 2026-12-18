"""Pure calculations of the whisper.cpp transcription: where the speech is, how it
is cut into clips, and which clips make up the language sample.

whisper.cpp's built-in --vad glues speech from both sides of a long silence into
one segment with a wrong timestamp, so Silero VAD finds the speech instead and
nearby speech is grouped into clips Whisper transcribes one by one."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

# Pauses shorter than this stay inside one clip (each clip costs a full 30 s Whisper pass).
JOIN_GAP_MS = 6_000
MAX_CLIP_MS = 28_000  # stay under Whisper's 30 s window
PAD_MS = 200
# Whisper guesses the language from its first 30 s window; short clips like
# "yeah" get it wrong, so it hears this much of the channel's longest clips.
LANGUAGE_SAMPLE_MS = 30_000

_VAD_SEGMENT = re.compile(r"start = ([\d.]+), end = ([\d.]+)")
_DETECTED = re.compile(r"auto-detected language: (\w+)")


@dataclass(frozen=True, slots=True)
class Clip:
    """A stretch of one chunk, in ms from the chunk's first sample."""

    start_ms: int
    end_ms: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


def parse_speech_regions(vad_output: str) -> list[tuple[int, int]]:
    """`whisper-vad-speech-segments` output -> [(start_ms, end_ms)]. The tool prints
    centiseconds."""
    return [(int(float(a) * 10), int(float(b) * 10)) for a, b in _VAD_SEGMENT.findall(vad_output)]


def group_into_clips(regions: Sequence[tuple[int, int]], duration_ms: int) -> list[Clip]:
    """Joins regions closer than JOIN_GAP_MS while the clip stays under
    MAX_CLIP_MS, then pads each clip by PAD_MS within the file."""
    joined: list[list[int]] = []
    for start, end in regions:
        if joined and start - joined[-1][1] <= JOIN_GAP_MS and end - joined[-1][0] <= MAX_CLIP_MS:
            joined[-1][1] = end
        else:
            joined.append([start, end])
    return [Clip(max(0, s - PAD_MS), min(duration_ms, e + PAD_MS)) for s, e in joined]


def fixed_clips(duration_ms: int) -> list[Clip]:
    """The whole file cut into back-to-back MAX_CLIP_MS windows: what Whisper hears
    without VAD (the ablation of `minutes eval transcription --without vad`)."""
    return [
        Clip(start, min(start + MAX_CLIP_MS, duration_ms))
        for start in range(0, duration_ms, MAX_CLIP_MS)
    ]


def language_sample(clips: Sequence[Clip]) -> list[int]:
    """Indices of the clips that make up the language sample: longest first (ties
    keep their order) until LANGUAGE_SAMPLE_MS is reached."""
    picked: list[int] = []
    total = 0
    for i in sorted(range(len(clips)), key=lambda i: -clips[i].duration_ms):
        picked.append(i)
        total += clips[i].duration_ms
        if total >= LANGUAGE_SAMPLE_MS:
            break
    return picked


def parse_detected_language(whisper_output: str) -> str:
    """The language whisper-cli printed with `-dl`, or `auto` when it printed none."""
    match = _DETECTED.search(whisper_output)
    return match.group(1) if match else "auto"
