"""Both channels' Whisper segments merged into transcript.md's turns: the port of
`scripts/merge.py` (#18), with the same filters, labels and order.

The microphone is "You". When voice separation found more than one voice on the
system audio, each "them" segment goes to the voice that speaks most during it:
"Them (Speaker 1)", "Them (Speaker 2)", numbered in order of appearance.
Otherwise the other side stays "Them".

Pure functions over domain values: the stage that reads and writes the files is
`transcription/pipeline.py`.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.speaker import Speaker
from minutes.domain.transcript import ChunkTranscript, Turn, VoiceTurn
from minutes.formats.audio_names import chunk_stem

ECHO_WINDOW_MS = 2000  # how far apart a mic segment and its system-audio source can be
ECHO_SIMILARITY = 0.6  # share of the mic segment's words heard on the system audio
MERGE_GAP_MS = 2500  # same speaker within this gap: one line in the transcript
REPEAT_WINDOW_MS = 60_000  # identical lines from one speaker within this: a Whisper loop
# [Music], (silence), ...: Whisper's descriptions of sound, not speech.
_NOT_SPEECH = re.compile(r"[\[\(].*[\]\)]")


@dataclass(slots=True)
class _Line:
    """A segment on its way into the transcript; `voice` and `speaker` are set by
    `_label`, and `end_ms` and `text` grow when lines are joined."""

    channel: Channel
    start_ms: int
    end_ms: int
    text: str
    voice: int | None = None
    speaker: Speaker | None = None


def merge_transcript(
    chunks: Iterable[tuple[AudioChunk, ChunkTranscript]], voices: Sequence[VoiceTurn]
) -> list[Turn]:
    """`chunks` are the `audio/<stem>.json` files, `voices` audio/speakers/turns.json
    (empty when voice separation found nothing)."""
    lines = _drop_repeats(_speech(chunks))
    theirs = sorted((s for s in lines if s.channel == Channel.THEM), key=lambda s: s.start_ms)
    lines = [s for s in lines if s.channel == Channel.THEM or not _is_echo(s, theirs)]
    lines.sort(key=lambda s: s.start_ms)
    _label(lines, voices)

    turns: list[_Line] = []
    for s in lines:
        last = turns[-1] if turns else None
        if last and last.speaker == s.speaker and s.start_ms - last.end_ms <= MERGE_GAP_MS:
            last.text += " " + s.text
            last.end_ms = s.end_ms
        else:
            turns.append(_Line(s.channel, s.start_ms, s.end_ms, s.text, s.voice, s.speaker))
    return [Turn(t.start_ms, t.speaker or Speaker.you(), t.text) for t in turns]


def _speech(chunks: Iterable[tuple[AudioChunk, ChunkTranscript]]) -> list[_Line]:
    # merge.py globs audio/*.json, sorted by name as text (them.300000 before them.5000).
    # Later sorts are stable, so this order decides ties between equal start times.
    ordered = sorted(chunks, key=lambda c: f"{chunk_stem(c[0])}.json")
    lines = []
    for _, transcript in ordered:
        for segment in transcript.segments:
            text = segment.text.strip()
            if not text or _NOT_SPEECH.fullmatch(text):
                continue
            lines.append(_Line(segment.channel, segment.start_ms, segment.end_ms, text))
    return lines


def spoken_lines(chunk: AudioChunk, transcript: ChunkTranscript) -> list[tuple[int, int]]:
    """When each line of one chunk that the merge keeps was said: no sound descriptions
    ("[Music]"), no Whisper loops."""
    return [(s.start_ms, s.end_ms) for s in _drop_repeats(_speech([(chunk, transcript)]))]


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower()))


def _is_echo(mine: _Line, theirs: list[_Line]) -> bool:
    """Without headphones the mic also hears the other people. Drop "You"
    segments that repeat what system audio captured at the same moment."""
    a = _words(mine.text)
    for other in theirs:
        if other.start_ms > mine.end_ms + ECHO_WINDOW_MS:
            break
        if other.end_ms < mine.start_ms - ECHO_WINDOW_MS:
            continue
        b = _words(other.text)
        if a and b and len(a & b) / len(a) >= ECHO_SIMILARITY:
            return True
    return False


def _drop_repeats(lines: list[_Line]) -> list[_Line]:
    """Whisper sometimes loops on noise ("So we're going to have to do that." x20).
    Keep only the first of identical lines from the same speaker within a minute."""
    kept: list[_Line] = []
    last_seen: dict[tuple[Channel, str], int] = {}
    for s in sorted(lines, key=lambda s: s.start_ms):
        key = (s.channel, " ".join(sorted(_words(s.text))))
        if key in last_seen and s.start_ms - last_seen[key] < REPEAT_WINDOW_MS:
            continue
        last_seen[key] = s.start_ms
        kept.append(s)
    return kept


def voice_of(start_ms: int, end_ms: int, voices: Sequence[VoiceTurn]) -> int | None:
    """The voice that speaks longest during a line, or None. On a tie, the voice
    that appears first in turns.json, as merge.py's `max` over a dict picks it."""
    spoken: dict[int | None, int] = {}
    for v in voices:
        overlap = min(v.end_ms, end_ms) - max(v.start_ms, start_ms)
        if overlap > 0:
            spoken[v.voice] = spoken.get(v.voice, 0) + overlap
    return max(spoken, key=lambda k: spoken[k]) if spoken else None


def _label(lines: list[_Line], voices: Sequence[VoiceTurn]) -> None:
    """Sets each line's speaker: You, Them, or Them (Speaker n)."""
    theirs = sorted((s for s in lines if s.channel == Channel.THEM), key=lambda s: s.start_ms)
    for s in theirs:
        s.voice = voice_of(s.start_ms, s.end_ms, voices)
    numbers: dict[int, int] = {}
    for s in theirs:
        if s.voice is not None and s.voice not in numbers:
            numbers[s.voice] = len(numbers) + 1
    for s in lines:
        if s.channel == Channel.ME:
            s.speaker = Speaker.you()
        # One voice on the other side needs no number.
        elif len(numbers) > 1 and s.voice is not None:
            s.speaker = Speaker.them(numbers[s.voice])
        else:
            s.speaker = Speaker.them()
