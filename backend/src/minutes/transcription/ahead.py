"""`minutes transcribe-ahead`: the slow steps of `minutes transcribe`, done on one finished
5-minute file while the meeting is still being recorded.

The app runs it over and over during a recording, one file per run, so that it can look at
the Mac before each one. It never decides anything about the transcript: it only fills what
`minutes transcribe` reads (Whisper's output, the voices' cache, `audio/ahead.json`), and
that job does whatever is missing. Echo removal works as it does there: a finished mic file
with speaker echo is replaced by the cleaned one, with the recording kept in
`audio/original/`. With the same files, the transcript is the same as without it. What makes
that true:

- only files the app has closed are read, and a mic file waits for the system audio that
  was playing during it, which echo removal needs;
- mic files are cleaned in order, each with the delay left by the one before;
- the language of a file is a guess from what was heard so far. The job chooses it again
  from the whole meeting, and transcribes again the files where the guess was wrong.

To be light on the Mac during a call, one thing runs at a time: the voices wait for Whisper.
"""

import tempfile
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from minutes.audio_prep.echo import REACH_MS, remove_echo
from minutes.audio_prep.wav import RATE, frame_count, is_closed
from minutes.domain.ahead import HeardFile
from minutes.domain.audio import AudioChunk, Channel
from minutes.ports.chunk_transcriber import ChunkAudio, Log
from minutes.ports.repository import MeetingId, MeetingRepository
from minutes.ports.voice_engine import VoiceEngine, VoiceEngineUnavailableError
from minutes.transcription.pipeline import Engines, load_ahead, timed
from minutes.transcription.stage import load_heard
from minutes.voices.ahead import Stoppable, separate_ahead
from minutes.voices.check import line_voices
from minutes.voices.embedding import EMBED_WORKERS
from minutes.voices.stage import FILE_ERRORS


def transcribe_next(
    repo: MeetingRepository, meeting_id: MeetingId, language: str, engines: Engines, log: Log
) -> AudioChunk | None:
    """Does the oldest file that is ready and not done, and returns it; None when there is
    none. Killed at any point, it leaves the file to be done again."""
    ahead = load_ahead(repo, meeting_id, engines.recognizer.model, log)
    closed = closed_chunks(repo, meeting_id)
    chunk = _next(repo, meeting_id, closed, set(ahead.files), engines)
    if chunk is None:
        return None

    delay = None
    if chunk.channel is Channel.ME:
        mics = [c for c in closed if c.channel is Channel.ME and c.offset_ms <= chunk.offset_ms]
        prepared = {c: ahead.files[c].echo_delay for c in mics if c in ahead.files}
        them = [c for c in closed if c.channel is Channel.THEM]
        with timed("Echo removal", log):
            remove_echo(repo, meeting_id, engines.canceller, log, [*mics, *them], prepared)
        delay = prepared[chunk]

    # The files done before are there for their clips: the language is the channel's.
    earlier = [
        ChunkAudio(c, repo.audio_path(meeting_id, c), heard, settled=True)
        for c in closed
        if c.channel is chunk.channel
        and (heard := load_heard(repo, meeting_id, c, ahead.files)) is not None
    ]
    audio = [*earlier, ChunkAudio(chunk, repo.audio_path(meeting_id, chunk))]
    with timed("Speech to text", log):
        result = engines.recognizer.transcribe(audio, language, log)[-1]
    repo.save_chunk_transcript(meeting_id, chunk, result.transcript)
    files = {**ahead.files, chunk: HeardFile(result.clips, delay)}
    repo.save_heard_ahead(meeting_id, replace(ahead, files=files))

    if chunk.channel is Channel.THEM and result.transcript.segments and engines.voices is not None:
        with timed("Voices", log):
            _voices(repo, meeting_id, chunk, engines.voices, log)
    return chunk


def closed_chunks(repo: MeetingRepository, meeting_id: MeetingId) -> list[AudioChunk]:
    """The files the recorder is done with: all but the newest of each channel, which is
    the one being written. The header is checked too, because the next file is created an
    instant before the last one is closed."""
    chunks = repo.audio_chunks(meeting_id)
    newest = {channel: _newest(chunks, channel) for channel in Channel}
    return [
        c for c in chunks if c != newest[c.channel] and is_closed(repo.audio_path(meeting_id, c))
    ]


def _own(chunks: Sequence[AudioChunk], channel: Channel) -> list[AudioChunk]:
    return [c for c in chunks if c.channel is channel]


def _newest(chunks: Sequence[AudioChunk], channel: Channel) -> AudioChunk | None:
    return max(_own(chunks, channel), key=lambda c: c.offset_ms, default=None)


def _next(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    closed: Sequence[AudioChunk],
    done: set[AudioChunk],
    engines: Engines,
) -> AudioChunk | None:
    chunks = repo.audio_chunks(meeting_id)
    todo = [c for c in closed if c not in done]
    ready = [c for c in todo if c.channel is Channel.THEM]
    # Only the oldest mic file: each one is cleaned with what the one before left. Without
    # a canceller (setup.sh not finished) the mic is left to the job, which says so.
    mics = [c for c in todo if c.channel is Channel.ME]
    # Nor before any system audio is finished (the devices can restart in the first seconds):
    # echo removal looks at no mic file then, and has no delay to hand on.
    heard_them = any(c.channel is Channel.THEM for c in closed)
    # Nor after one that was not closed right: the job repairs that one first.
    gap = any(
        c not in closed and c.offset_ms < mic.offset_ms
        for c in _own(chunks, Channel.ME)
        for mic in mics[:1]
    )
    if mics and heard_them and not gap and engines.canceller is not None:
        end_ms = (
            mics[0].offset_ms + frame_count(repo.audio_path(meeting_id, mics[0])) * 1000 // RATE
        )
        # Every system-audio file still open, or not closed right, starts after what echo
        # removal reads: the reference is then the one the job would have.
        unread = [c for c in _own(chunks, Channel.THEM) if c not in closed]
        if unread and all(c.offset_ms >= end_ms + REACH_MS for c in unread):
            ready.append(mics[0])
    # On a tie the system audio, first in the list: most of the speech is there.
    return min(ready, key=lambda c: c.offset_ms, default=None)


def _voices(
    repo: MeetingRepository, meeting_id: MeetingId, chunk: AudioChunk, engine: VoiceEngine, log: Log
) -> None:
    """The file's voices and, when it has more than one, those of its lines for the voice
    check. Any failure saves nothing, and the job meets it again: a cancel kills `speech`
    too, which looks the same."""
    engine = Stoppable(engine)
    try:
        if not engine.available():
            return
        with tempfile.TemporaryDirectory(prefix="minutes-ahead-") as tmp:
            work = Path(tmp)
            voices = repo.load_speaker_cache(meeting_id, chunk)
            if voices is None:
                voices = separate_ahead(repo, meeting_id, engine, chunk, work)
            # With one voice on the other side, the check has nothing to compare.
            if voices is not None and len(voices.embeddings) > 1:
                line_voices(repo, meeting_id, chunk, engine, work, log, EMBED_WORKERS)
    except (VoiceEngineUnavailableError, *FILE_ERRORS) as error:
        log(f"Voices left for later: {error}")
