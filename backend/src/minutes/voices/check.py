"""The voice check: a second look at who speaks in each line of the system audio.

The diarizer's main fault on the fixtures is not a line shared by two people but a
clean line, one person speaking for 2 to 5 seconds, given to somebody else. So each
Whisper line gets its own voice embedding, each voice the average of its lines, and
a line that sounds clearly more like another voice moves to it. The averages are
then taken again, until no line moves.

It only moves lines between the voices separation found: it never adds or merges
one, and a line it cannot judge keeps its label. The result goes back into
turns.json, so the merge reads it as before.
"""

import tempfile
import wave
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from minutes.audio_prep.stage import print_flushed
from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.transcript import VoiceTurn
from minutes.domain.voices import LineVoice
from minutes.formats.audio_names import chunk_stem
from minutes.ports.chunk_transcriber import Log
from minutes.ports.repository import MeetingId, MeetingRepository
from minutes.ports.voice_engine import VoiceEngine, VoiceEngineUnavailableError
from minutes.transcription.merge import spoken_lines, voice_of
from minutes.voices.embedding import EMBED_WORKERS, embed_each
from minutes.voices.linking import cosine, normalized
from minutes.voices.stage import FILE_ERRORS

# Shorter lines ("Yes.") hold too little voice to judge, and keep their label.
MIN_LINE_MS = 500
# How much more a line must sound like another voice (cosine) before it moves. On the
# fixtures 0 to 0.15 gave the same result within half a point; this keeps near ties still.
MARGIN = 0.05
# Speech averaged into one voice, longest lines first: they are the cleanest.
VOICE_MS = 30_000
MAX_ROUNDS = 5  # it settles in one or two; the limit only rules out a cycle


@dataclass(frozen=True, slots=True)
class Line:
    """One line on the meeting timeline, with the voice separation gave it."""

    start_ms: int
    end_ms: int
    embedding: tuple[float, ...]  # unit length
    voice: int


def check_voices(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    engine: VoiceEngine,
    log: Log = print_flushed,
    workers: int = EMBED_WORKERS,
) -> None:
    """Corrects turns.json in place. Embeddings are kept in each chunk's voice cache,
    so a cancelled run resumes where it stopped."""
    if not engine.available():
        return  # separation already said so; turns.json may be from an earlier run
    turns = repo.load_voice_turns(meeting_id) or []
    if len({t.voice for t in turns if t.voice is not None}) < 2:
        return  # nobody to confuse: most one-on-one calls pay nothing
    chunks = [c for c in repo.audio_chunks(meeting_id) if c.channel == Channel.THEM]
    lines: list[Line] = []
    with tempfile.TemporaryDirectory(prefix="minutes-voices-") as tmp:
        for i, chunk in enumerate(chunks, 1):
            log(f"STATUS Checking voices ({i}/{len(chunks)})")
            try:
                heard = _line_voices(repo, meeting_id, chunk, engine, Path(tmp), log, workers)
            except VoiceEngineUnavailableError as error:
                # Half the lines would skew the averages: the labels stay as they are.
                log(f"Voice check stopped: speech can't run ({error})")
                return
            except FILE_ERRORS as error:
                log(f"{chunk_stem(chunk)}.wav: no voice check ({error})")
                continue
            for h in heard:
                start, end = chunk.offset_ms + h.start_ms, chunk.offset_ms + h.end_ms
                voice = voice_of(start, end, turns)
                if voice is not None:
                    lines.append(Line(start, end, h.embedding, voice))
    voices = closest_voices(lines)
    moved = [(x, v) for x, v in zip(lines, voices, strict=True) if v != x.voice]
    for line, voice in moved:
        # Lines can overlap a little (padded clips, a last line past its file): a
        # moved line gives way to the next one, or it would relabel that one too.
        later = [x.start_ms for x in lines if line.start_ms < x.start_ms < line.end_ms]
        turns = give_to(turns, line.start_ms, min([line.end_ms, *later]), voice)
    if moved:
        repo.save_voice_turns(meeting_id, turns)
    log(f"Voice check: {len(moved)} of {len(lines)} lines moved to another voice")


def closest_voices(lines: Sequence[Line]) -> list[int]:
    """The voice of each line after the check."""
    voices = [x.voice for x in lines]
    for _ in range(MAX_ROUNDS):
        averages = {v: _average(lines, voices, v) for v in sorted(set(voices))}
        new = []
        for line, own in zip(lines, voices, strict=True):
            similarity = {v: cosine(line.embedding, a) for v, a in averages.items()}
            best = max(similarity, key=lambda v: similarity[v])
            new.append(best if similarity[best] > similarity[own] + MARGIN else own)
        if new == voices:
            break
        voices = new
    return voices


def _average(lines: Sequence[Line], voices: Sequence[int], voice: int) -> list[float]:
    """The voice's embedding: its longest lines, weighted by their length."""
    own = [x for x, v in zip(lines, voices, strict=True) if v == voice]
    total = [0.0] * len(own[0].embedding)
    ms = 0
    for line in sorted(own, key=lambda x: x.start_ms - x.end_ms):
        if ms >= VOICE_MS:
            break
        duration = line.end_ms - line.start_ms
        ms += duration
        for k, x in enumerate(line.embedding):
            total[k] += x * duration
    return normalized(total)


def give_to(turns: Sequence[VoiceTurn], start_ms: int, end_ms: int, voice: int) -> list[VoiceTurn]:
    """The turns with [start_ms, end_ms] spoken by `voice` alone."""
    kept = [VoiceTurn(start_ms, end_ms, voice)]
    for t in turns:
        if t.start_ms < start_ms:
            kept.append(replace(t, end_ms=min(t.end_ms, start_ms)))
        if t.end_ms > end_ms:
            kept.append(replace(t, start_ms=max(t.start_ms, end_ms)))
    return sorted(kept, key=lambda t: (t.start_ms, t.end_ms))


def _line_voices(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    chunk: AudioChunk,
    engine: VoiceEngine,
    work: Path,
    log: Log,
    workers: int,
) -> list[LineVoice]:
    """One embedding per line of the chunk that is long enough, from the cache when an
    earlier run already made it."""
    cache = repo.load_speaker_cache(meeting_id, chunk)
    transcript = repo.load_chunk_transcript(meeting_id, chunk)
    if cache is None or transcript is None:
        return []  # not separated: its lines have no voice to check
    # Only what the merge will keep: minutes of "[Music]" given to a voice would
    # become its average, and its real lines would move away from it.
    spans = [
        (start - chunk.offset_ms, end - chunk.offset_ms)
        for start, end in spoken_lines(chunk, transcript)
        if end - start >= MIN_LINE_MS
    ]
    known = {(x.start_ms, x.end_ms): x for x in cache.lines}
    lines = {span: known[span] for span in spans if span in known}
    missing = [span for span in spans if span not in known]
    samples = [work / f"{chunk_stem(chunk)}.{start}-{end}.wav" for start, end in missing]

    def done(i: int, result: tuple[float, ...] | Exception) -> None:
        start, end = missing[i]
        if isinstance(result, Exception):
            log(f"{chunk_stem(chunk)}.wav: no voice for the line at {start} ms ({result})")
            # Remembered as empty: offline, asking again would stop the whole check.
            result = ()
        lines[start, end] = LineVoice(start, end, result)

    try:
        with wave.open(str(repo.audio_path(meeting_id, chunk))) as source:
            for (start, end), sample in zip(missing, samples, strict=True):
                _cut(source, start, end, sample)
        embed_each(engine, samples, done, FILE_ERRORS, workers)
    finally:
        # Also when cancelled (SystemExit) or stopped: what was embedded is not lost.
        if any(span in lines for span in missing):
            kept = tuple(lines[span] for span in spans if span in lines)
            repo.save_speaker_cache(meeting_id, chunk, replace(cache, lines=kept))
        for sample in samples:
            sample.unlink(missing_ok=True)
    return [lines[span] for span in spans if lines[span].embedding]


def _cut(source: wave.Wave_read, start_ms: int, end_ms: int, target: Path) -> None:
    rate = source.getframerate()
    # Whisper's last line can end a little past the file.
    source.setpos(min(start_ms * rate // 1000, source.getnframes()))
    with wave.open(str(target), "wb") as out:
        out.setparams(source.getparams())
        out.writeframes(source.readframes((end_ms - start_ms) * rate // 1000))
