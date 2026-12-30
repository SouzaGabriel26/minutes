"""Removes the other participants from the mic channel when they leak in from
the speakers (no headphones). Ported from `scripts/aec.py`.

The "them" channel is exactly what the speakers played, so it's a perfect
reference for an acoustic echo canceller. Steps for each mic chunk:

1. Build the matching stretch of "them" audio from the system chunks.
2. Estimate the speaker→mic delay by correlating energy envelopes.
3. Run echo cancellation + residual echo suppression.
4. Decide with the linear canceller alone, which can only remove sound that
   matches the reference (residual suppression would also "reduce" plain mic
   noise). Only if it finds real echo, keep the fully cleaned audio, so
   headset recordings pass through untouched.

The app splits recordings into ~5 min files. Each mic file is processed on
its own, reading only the stretch of "them" audio it overlaps, so memory stays
flat however long the meeting is. Because the canceller starts from scratch on
every file, it is first fed the end of the previous mic file (warm-up) and
that part is dropped; a file too short to measure the delay reuses the last one.
Files under 5 s (cut right before Stop or a device change) are too short to
confirm echo and stay as recorded; merge.py's text filter catches what's left.

Originals are kept in audio/original/ so re-running is safe.
"""

import math
from array import array
from collections.abc import Callable, MutableMapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from minutes.audio_prep.levels import window_rms
from minutes.audio_prep.wav import RATE, frame_count, ms_to_samples, read_samples, write_samples
from minutes.domain.audio import AudioChunk, Channel
from minutes.ports.echo_canceller import FRAME, EchoCanceller
from minutes.ports.repository import MeetingId, MeetingRepository

LEAD_MS = 40  # feed the reference slightly ahead of the echo
ENVELOPE_MS = 10
MAX_DELAY_MS = 2_000
MIN_ECHO_REDUCTION_DB = 6.0
REFERENCE_ACTIVE_RMS = 300  # int16 RMS above which "them" is playing
MIN_ECHO_RMS = 100  # about -50 dBFS
NOISE_MARGIN = 4  # 12 dB above the mic's noise floor
MIN_ECHO_FRAMES = 250  # 5 s of audible echo before trusting the measurement
WARMUP_MS = 10_000  # previous mic audio fed to the canceller so it has adapted when the file starts
CONTIGUOUS_MS = 50  # files this close are one continuous recording split in two
# How far past a mic file's end its reference is read: the echo can only be that much off.
REACH_MS = MAX_DELAY_MS + LEAD_MS
# Correlate up to this many windows of this many envelope steps (60 s) where
# the reference is busiest.
DELAY_WINDOWS = 3
DELAY_WINDOW_STEPS = 6_000

Log = Callable[[str], None]


# --- pure calculations ---


def envelope(samples: array) -> list[float]:
    """log10 of the RMS of every `ENVELOPE_MS` step: loudness over time."""
    return [math.log10(r + 1) for r in window_rms(samples, RATE * ENVELOPE_MS // 1000)]


def estimate_delay(mic: array, ref: array) -> int | None:
    """Samples by which the echo in the mic trails the reference, or None when
    the audio is too short to tell."""
    mic_env, ref_env = envelope(mic), envelope(ref)
    n = min(len(mic_env), len(ref_env))
    max_lag = MAX_DELAY_MS // ENVELOPE_MS
    if n < 10 * max_lag:
        return None
    window = min(n - 2 * max_lag, DELAY_WINDOW_STEPS)
    starts = sorted(
        range(max_lag, n - window - max_lag + 1, window),
        key=lambda s: -sum(ref_env[s : s + window]),
    )[:DELAY_WINDOWS]
    scores = [0.0] * (2 * max_lag + 1)
    for s in starts:
        r = ref_env[s : s + window]
        r_mean = sum(r) / window
        r = [x - r_mean for x in r]
        for i, lag in enumerate(range(-max_lag, max_lag + 1)):
            m = mic_env[s + lag : s + lag + window]
            m_mean = sum(m) / window
            # Same arithmetic, in the same order, as aec.py: the argmax below
            # must not flip on a rounding difference.
            scores[i] += sum(a * (b - m_mean) for a, b in zip(r, m, strict=False))
    best = max(range(len(scores)), key=scores.__getitem__)
    return (best - max_lag) * RATE * ENVELOPE_MS // 1000


def echo_reduction_db(mic: array, cleaned: array, ref: array) -> float:
    """Median energy removed per frame while the reference was playing and the
    mic actually picked something up. Real echo is audible energy; near-silent
    frames (a headset mic while others talk) would give meaningless ratios.
    The median ignores the minority of frames where you talk over them, which
    rightly stay in the mic."""
    levels_of = (window_rms(a, FRAME) for a in (mic, cleaned, ref))
    frames = list(zip(*levels_of, strict=True))
    if not frames:
        return 0.0
    levels = sorted(f[0] for f in frames)
    noise_floor = levels[len(levels) // 5]
    audible = max(MIN_ECHO_RMS, NOISE_MARGIN * noise_floor)
    reductions = sorted(
        20 * math.log10(mic_rms / (out_rms + 1))
        for mic_rms, out_rms, ref_rms in frames
        if ref_rms > REFERENCE_ACTIVE_RMS and mic_rms > audible
    )
    if len(reductions) < MIN_ECHO_FRAMES:
        return 0.0
    return reductions[len(reductions) // 2]


# --- the stage ---


class EchoDecision(StrEnum):
    REMOVED = "removed"  # cleaned audio replaced the chunk; the recording is in original/
    KEPT = "kept"  # no echo: the chunk is the recording
    TOO_SHORT = "too short"  # no delay could be measured: left as it was


@dataclass(frozen=True, slots=True)
class _SystemChunk:
    offset: int  # samples from the meeting start
    frames: int
    path: Path


@dataclass(frozen=True, slots=True)
class _MicChunk:
    chunk: AudioChunk
    offset: int
    length: int


def reference_for(start: int, length: int, system: list[_SystemChunk]) -> array:
    """The system audio that played during [start, start + length) samples,
    silence where none did. Only the overlapping parts are read."""
    ref = array("h", bytes(2 * length))
    for seg in system:
        lo, hi = max(start, seg.offset), min(start + length, seg.offset + seg.frames)
        if lo < hi:
            ref[lo - start : hi - start] = read_samples(seg.path, lo - seg.offset, hi - lo)
    return ref


def remove_echo(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    canceller: EchoCanceller | None,
    log: Log,
    chunks: Sequence[AudioChunk] | None = None,
    prepared: MutableMapping[AudioChunk, int | None] | None = None,
) -> dict[AudioChunk, EchoDecision]:
    """Cleans every mic chunk that has speaker echo, as aec.py does, and returns
    what was decided for each. `canceller` is None when speexdsp is missing.

    Cancel can stop the job at any point, so neither a chunk nor its copy in
    original/ is ever partial: the repository writes each aside and renames it
    into place.

    During a recording, `chunks` holds the files to look at, since the newest ones are
    still being written, and only those are read. `prepared` has the mic files done
    before, which are skipped, each with the delay known after it; the ones done here
    are added to it."""
    prepared = {} if prepared is None else prepared
    repo.discard_audio_temps(meeting_id)  # left by a cancelled run
    chunks = repo.audio_chunks(meeting_id) if chunks is None else chunks
    system = [
        _SystemChunk(ms_to_samples(c.offset_ms), frame_count(path), path)
        for c in chunks
        if c.channel is Channel.THEM
        for path in [repo.audio_path(meeting_id, c)]
    ]
    mic_chunks = [c for c in chunks if c.channel is Channel.ME]  # sorted by offset
    if not system or not mic_chunks:
        return {}
    if canceller is None:
        log("speexdsp not installed, skipping echo removal (run setup.sh)")
        return {}

    decisions: dict[AudioChunk, EchoDecision] = {}
    last_delay: int | None = None
    previous: _MicChunk | None = None
    for chunk in mic_chunks:
        if chunk in prepared:
            last_delay = prepared[chunk]
            frames = frame_count(repo.audio_path(meeting_id, chunk))
            previous = _MicChunk(chunk, ms_to_samples(chunk.offset_ms), frames)
            continue
        name = repo.audio_path(meeting_id, chunk).name
        source = _recording(repo, meeting_id, chunk)
        mic = read_samples(source)
        current = _MicChunk(chunk, ms_to_samples(chunk.offset_ms), len(mic))
        # Echo can't be confirmed in less audio than MIN_ECHO_FRAMES (a file
        # cut right before Stop or a device change), so leave it as recorded.
        delay = None
        if len(mic) >= MIN_ECHO_FRAMES * FRAME:
            delay = estimate_delay(mic, reference_for(current.offset, len(mic), system))
            if delay is None:
                delay = last_delay
        if delay is None:
            log(f"{name}: too short to check for echo")
            decisions[chunk] = EchoDecision.TOO_SHORT
            prepared[chunk] = last_delay
            previous = current
            continue
        last_delay = delay
        lead = delay - ms_to_samples(LEAD_MS)

        # Warm up on the end of the previous file when this one continues it.
        warmup = array("h")
        if previous and _contiguous(previous, current):
            take = min(previous.length, ms_to_samples(WARMUP_MS))
            # Looked up again: the previous chunk may have just been replaced.
            warmup = read_samples(
                _recording(repo, meeting_id, previous.chunk), previous.length - take, take
            )
        full_mic = warmup + mic
        # Reading the reference `lead` samples earlier aligns it with the echo.
        full_ref = reference_for(current.offset - len(warmup) - lead, len(full_mic), system)
        previous = current

        linear = canceller.cancel(full_mic, full_ref, suppress_residual=False)[len(warmup) :]
        reduction = echo_reduction_db(mic, linear, full_ref[len(warmup) :])
        if reduction < MIN_ECHO_REDUCTION_DB:
            log(f"{name}: no echo found ({reduction:.1f} dB), kept original")
            decisions[chunk] = EchoDecision.KEPT
            prepared[chunk] = delay
            if source != repo.audio_path(meeting_id, chunk):  # an earlier run cleaned it
                repo.restore_original_audio(meeting_id, chunk)
            continue
        # The copy comes first, because a later run prefers original/ as its source.
        if source == repo.audio_path(meeting_id, chunk):
            repo.keep_original_audio(meeting_id, chunk)
        cleaned = canceller.cancel(full_mic, full_ref, suppress_residual=True)[len(warmup) :]
        repo.replace_audio(meeting_id, chunk, _writer(cleaned))
        decisions[chunk] = EchoDecision.REMOVED
        prepared[chunk] = delay
        log(f"{name}: removed echo ({reduction:.1f} dB, delay {delay * 1000 // RATE} ms)")
    return decisions


def _recording(repo: MeetingRepository, meeting_id: MeetingId, chunk: AudioChunk) -> Path:
    """The unprocessed recording: original/ if an earlier run kept it there."""
    return repo.original_audio_path(meeting_id, chunk) or repo.audio_path(meeting_id, chunk)


def _writer(samples: array) -> Callable[[Path], None]:
    return lambda temp: write_samples(temp, samples)


def _contiguous(previous: _MicChunk, current: _MicChunk) -> bool:
    gap = abs(previous.offset + previous.length - current.offset)
    return gap * 1000 // RATE <= CONTIGUOUS_MS
