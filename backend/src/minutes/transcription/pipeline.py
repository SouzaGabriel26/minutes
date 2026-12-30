"""The whole transcription job, `minutes transcribe`: the port of
`scripts/transcribe.sh` (#18), with the same steps, order, `STATUS` lines and
cancel safety.

1. Legacy `.caf` recordings become WAV chunks.
2. Audio preparation: header repair, then speaker-echo removal (`audio_prep/`).
3. Speech to text, chunk by chunk (`transcription/stage.py`).
4. Voice separation on the system audio, started along with step 3, then a check of
   each line's voice (`voices/`). Optional: if it breaks, the transcript still gets written with a
   single "Them".
5. The merge into transcript.md (`transcription/merge.py`).
6. What `minutes transcribe-ahead` did during the recording (`transcription/ahead.py`)
   is reused in steps 2 to 4, and forgotten once the transcript is saved.
7. Unless audio is kept, the audio is deleted, last and only once the transcript
   has a line, so a run cancelled at any point can be run again.
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from functools import partial

from minutes.audio_prep.stage import prepare_audio, print_flushed
from minutes.domain.ahead import HeardAhead
from minutes.domain.audio import Channel
from minutes.domain.transcript import Turn
from minutes.ports.audio_converter import AudioConverter
from minutes.ports.chunk_transcriber import ChunkTranscriber, Log
from minutes.ports.echo_canceller import EchoCanceller
from minutes.ports.repository import MeetingId, MeetingRepository
from minutes.ports.voice_engine import VoiceEngine
from minutes.transcription.merge import merge_transcript
from minutes.transcription.stage import transcribe_audio
from minutes.voices.ahead import VoicesAhead
from minutes.voices.check import check_voices
from minutes.voices.stage import separate_voices


@dataclass(frozen=True, slots=True)
class Engines:
    """The tools each step runs, injected so tests use fakes."""

    converter: AudioConverter
    canceller: EchoCanceller | None  # None: speexdsp missing, the mic is kept as recorded
    recognizer: ChunkTranscriber
    voices: VoiceEngine | None  # None: voice separation off (an ablation), one "Them"
    check_voices: bool = True  # False: labels as the diarizer gave them (an ablation)


@contextmanager
def timed(step: str, log: Log) -> Iterator[None]:
    """Says in the job's log how long a step took: where the time went on a real
    meeting cannot be measured again once its audio is deleted."""
    started = time.monotonic()
    yield
    log(f"{step} took {time.monotonic() - started:.0f} s")


def load_ahead(repo: MeetingRepository, meeting_id: MeetingId, model: str, log: Log) -> HeardAhead:
    """What was transcribed during the recording, by the same model. Empty otherwise."""
    try:
        ahead = repo.load_heard_ahead(meeting_id)
    except (ValueError, OSError) as e:
        log(f"cannot read ahead.json, starting from the audio: {e}")
        ahead = None
    return ahead if ahead is not None and ahead.model == model else HeardAhead(model)


def remote_attendees(repo: MeetingRepository, meeting_id: MeetingId) -> int | None:
    """How many people can be on the other side: every attendee but the person
    recording. None when meta.json lists no attendees, or when the meeting cannot
    be read (an odd summary must not cost the voices)."""
    try:
        attendees = repo.load(meeting_id).meeting.attendees
    except (ValueError, OSError):
        return None
    return max(len(attendees) - 1, 1) if attendees else None


def transcribe_meeting(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    language: str,
    engines: Engines,
    *,
    keep_audio: bool,
    log: Log = print_flushed,
) -> list[Turn]:
    """Writes transcript.md and returns its turns. Raises `TranscriptionError`, or
    `ValueError`/`OSError` for a file no step can read."""
    # Meetings recorded by the first version saved raw .caf files.
    for chunk, source in repo.legacy_audio(meeting_id):
        log("STATUS Converting audio")
        repo.replace_audio(meeting_id, chunk, partial(engines.converter.to_wav, source))
        repo.delete_legacy_audio(meeting_id, chunk)

    ahead_files = load_ahead(repo, meeting_id, engines.recognizer.model, log).files
    if ahead_files:
        log(f"{len(ahead_files)} files were transcribed during the recording")
    with timed("Audio preparation", log):
        prepared = {c: f.echo_delay for c, f in ahead_files.items() if c.channel is Channel.ME}
        prepare_audio(repo, meeting_id, engines.canceller, log, prepared)
    # The voices are looked for at the same time: the two use different parts of the
    # chip, and what is not ready when Whisper ends is done below.
    ahead = nullcontext()
    if engines.voices is not None:
        ahead = VoicesAhead(repo, meeting_id, engines.voices)
    started = time.monotonic()
    with ahead as voices:
        if voices is not None:
            voices.start()
        transcribe_audio(repo, meeting_id, engines.recognizer, language, log, ahead_files)
        heard = time.monotonic()
        log(f"Speech to text took {heard - started:.0f} s")
        if engines.voices is not None:
            log("STATUS Separating voices")  # leaving waits for the file being done

    if engines.voices is not None:
        log(f"Waiting for the voices took {time.monotonic() - heard:.0f} s")

    # Tell the voices on the other side apart, so "Them" becomes Speaker 1, 2...
    # After Whisper, so files without speech are skipped.
    if engines.voices is None:
        log('Voice separation off; the other side stays "Them"')
    else:
        with timed("Voice separation after it", log):
            _separate(repo, meeting_id, engines.voices, log)
        if engines.check_voices:
            with timed("Voice check", log):
                _check(repo, meeting_id, engines.voices, log)

    log("STATUS Merging transcript")
    chunks = []
    for chunk in repo.transcribed_chunks(meeting_id):
        transcript = repo.load_chunk_transcript(meeting_id, chunk)
        if transcript is not None:
            chunks.append((chunk, transcript))
    # turns.json may be from an earlier run when voice separation is unavailable
    # now, as merge.py reads whatever is there. Turned off, it is not read at all.
    voice_turns = repo.load_voice_turns(meeting_id) if engines.voices is not None else None
    turns = merge_transcript(chunks, voice_turns or [])
    repo.save_transcript(meeting_id, turns)
    repo.delete_heard_ahead(meeting_id)
    # A new transcript can number the voices differently, so names given to the old
    # labels would land on other people: they are dropped, and the next summary
    # names the new labels.
    try:
        if repo.load_speaker_names(meeting_id):
            repo.save_speaker_names(meeting_id, ())
            log("Speaker names cleared: the voices may be numbered differently now")
    except (ValueError, OSError) as e:
        log(f"cannot clear speakers.json: {e}")
    log(f"{len(turns)} turns written to transcript.md")

    # Audio is only needed to transcribe. Once there's a transcript, delete it
    # unless the app is set to keep it (Settings → Keep audio after transcribing).
    if not keep_audio and turns:
        log("STATUS Deleting audio")
        repo.delete_audio(meeting_id)
    log("STATUS Done")
    return turns


def _separate(
    repo: MeetingRepository, meeting_id: MeetingId, voices: VoiceEngine, log: Log
) -> None:
    try:
        separate_voices(repo, meeting_id, voices, log, remote_attendees(repo, meeting_id))
    except Exception as e:  # optional, like `diarize.py || echo ...` in transcribe.sh
        log(f"{type(e).__name__}: {e}")
        log('Voice separation failed; the other side stays "Them"')


def _check(repo: MeetingRepository, meeting_id: MeetingId, voices: VoiceEngine, log: Log) -> None:
    try:
        check_voices(repo, meeting_id, voices, log)
    except Exception as e:  # optional too: the labels voice separation gave stay
        log(f"{type(e).__name__}: {e}")
        log("Voice check failed; the voices stay as separated")
