"""The voice separation stage of `minutes transcribe`: who on the system-audio
channel spoke when. Same steps, cache, `STATUS` and log lines as `scripts/diarize.py`.

For each "them" chunk that has speech:

1. the engine splits the chunk into turns by local speaker;
2. each local speaker's longest turns (up to EMBED_SECONDS) become a voice embedding;
3. the embeddings are clustered across chunks (`linking.py`), so the same voice
   gets the same number in every chunk.

Output: audio/speakers/turns.json on the meeting timeline, which the merge uses to
label "Them" lines. Each chunk's result is cached, so a cancelled run resumes
where it stopped.
"""

import shutil
import tempfile
import wave
from pathlib import Path

from minutes.audio_prep.stage import print_flushed
from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.transcript import VoiceTurn
from minutes.domain.voices import ChunkVoices, LocalTurn
from minutes.formats.audio_names import chunk_stem
from minutes.ports.chunk_transcriber import Log
from minutes.ports.repository import MeetingId, MeetingRepository
from minutes.ports.voice_engine import VoiceEngine, VoiceEngineUnavailableError
from minutes.voices.embedding import embed_each
from minutes.voices.linking import LocalSpeaker, link_voices

EMBED_SECONDS = 30.0  # speech per (file, speaker) fed to the embedding model; longest turns first
MIN_EMBED_SECONDS = 2.0  # less gives a noisy embedding: such a speaker joins the closest voice
# What one unreadable or odd file can raise: a short or damaged WAV header, a
# turn past the end of the file, unexpected JSON from the engine. That file loses
# its labels; the others still get theirs.
FILE_ERRORS = (ValueError, KeyError, TypeError, EOFError, OSError, wave.Error)


def separate_voices(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    engine: VoiceEngine,
    log: Log = print_flushed,
    max_voices: int | None = None,
) -> list[VoiceTurn] | None:
    """Saves and returns the meeting's voice turns, or None when the engine is not
    installed (the other side stays a single "Them" and turns.json is left alone).
    `max_voices` is how many remote voices the attendee list leads to expect (`link_voices`).
    `speech` is not told it: `--max-speakers` made Community-1 merge different people
    inside a file, which no linking can undo (measured on the multi-person fixtures)."""
    if not engine.available():
        log('speech is not installed (run setup.sh): the other side stays a single "Them"')
        return None
    chunks = [c for c in repo.audio_chunks(meeting_id) if c.channel == Channel.THEM]
    work = Path(tempfile.mkdtemp(prefix="minutes-diarize-"))
    try:
        items: list[LocalSpeaker] = []
        turns: list[tuple[int, int, int]] = []
        for i, chunk in enumerate(chunks, 1):
            name = f"{chunk_stem(chunk)}.wav"
            try:
                # Even when cached: the voices are looked for while Whisper is still
                # running (`ahead.py`), and it may have heard no words in this file.
                speaks = long_enough(repo.audio_path(meeting_id, chunk)) and _has_speech(
                    repo, meeting_id, chunk
                )
            except FILE_ERRORS as error:
                log(f"{name}: unreadable ({error!r})")
                continue
            # Not cached: a later Transcribe Again (another language) may find speech here.
            if not speaks:
                continue
            result = repo.load_speaker_cache(meeting_id, chunk)
            if result is None:
                log(f"STATUS Separating voices ({i}/{len(chunks)})")
                try:
                    result = separate_file(engine, repo.audio_path(meeting_id, chunk), work, log)
                except VoiceEngineUnavailableError as error:
                    # The files already done keep their labels; the rest stay "Them".
                    log(f"Voice separation stopped: speech can't run ({error})")
                    break
                except FILE_ERRORS as error:
                    # One bad file only loses its labels; its lines stay "Them".
                    log(f"{name}: diarization failed ({error})")
                    continue
                repo.save_speaker_cache(meeting_id, chunk, result)
            index = {}
            for speaker, seconds in result.seconds.items():
                index[speaker] = len(items)
                items.append(
                    LocalSpeaker(chunk_stem(chunk), result.embeddings.get(speaker), seconds)
                )
            for t in result.turns:
                turns.append(
                    (
                        chunk.offset_ms + int(t.start_s * 1000),
                        chunk.offset_ms + int(t.end_s * 1000),
                        index[t.key],
                    )
                )

        voice = link_voices(items, max_voices, log)
        output = [VoiceTurn(s, e, voice[i]) for s, e, i in sorted(turns)]
        repo.save_voice_turns(meeting_id, output)
        voices = {v for v in voice if v is not None}
        log(f"{len(items)} speakers across {len(chunks)} files linked into {len(voices)} voices")
        return output
    finally:
        shutil.rmtree(work, ignore_errors=True)


def long_enough(wav: Path) -> bool:
    """At least a second of audio: shorter files are skipped."""
    with wave.open(str(wav)) as w:
        return w.getnframes() >= w.getframerate()


def _has_speech(repo: MeetingRepository, meeting_id: MeetingId, chunk: AudioChunk) -> bool:
    """Whisper found words in this chunk (speech to text runs first). Skips the
    silent stretches, which cost ~20 s each to diarize for nothing."""
    transcript = repo.load_chunk_transcript(meeting_id, chunk)
    return transcript is None or bool(transcript.segments)


def separate_file(engine: VoiceEngine, wav: Path, work: Path, log: Log) -> ChunkVoices:
    """Who speaks when in one file, with an embedding per local speaker."""
    return _embed(engine, wav, tuple(engine.diarize(wav)), work, log)


def _embed(
    engine: VoiceEngine, wav: Path, turns: tuple[LocalTurn, ...], work: Path, log: Log
) -> ChunkVoices:
    """One embedding per local speaker, from up to EMBED_SECONDS of its longest turns."""
    by_speaker: dict[str, list[LocalTurn]] = {}
    for t in turns:
        by_speaker.setdefault(t.key, []).append(t)
    embeddings: dict[str, tuple[float, ...]] = {}
    seconds: dict[str, float] = {}
    samples: dict[str, Path] = {}
    with wave.open(str(wav)) as source:
        rate = source.getframerate()
        params = source.getparams()
        for speaker, own in by_speaker.items():
            seconds[speaker] = sum(t.end_s - t.start_s for t in own)
            if seconds[speaker] < MIN_EMBED_SECONDS:
                continue
            picked: list[LocalTurn] = []
            total = 0.0
            for t in sorted(own, key=lambda t: t.start_s - t.end_s):
                if total >= EMBED_SECONDS:
                    break
                picked.append(t)
                total += t.end_s - t.start_s
            sample = work / f"{wav.stem}.{speaker}.wav"
            with wave.open(str(sample), "wb") as out:
                out.setparams(params)
                for t in sorted(picked, key=lambda t: t.start_s):
                    # The diarizer's last turn can end a few frames past the file.
                    source.setpos(min(int(t.start_s * rate), source.getnframes()))
                    out.writeframes(source.readframes(int((t.end_s - t.start_s) * rate)))
            samples[speaker] = sample
    speakers = list(samples)

    def done(i: int, result: tuple[float, ...] | Exception) -> None:
        if isinstance(result, Exception):
            log(f"{wav.name}: no embedding for speaker {speakers[i]} ({result})")
        else:
            embeddings[speakers[i]] = result

    # One at a time: a sample this long takes about 1 GB, and Whisper may be running too
    # (`ahead.py`). More of them peaked at 3.6 GB to save under a second per file.
    embed_each(engine, list(samples.values()), done, FILE_ERRORS, workers=1)
    return ChunkVoices(turns, embeddings, seconds)
