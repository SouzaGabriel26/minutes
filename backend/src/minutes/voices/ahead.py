"""Voice separation ahead of its step: while Whisper runs, or during the recording.

Diarization runs mostly on the Neural Engine and Whisper on the GPU, so the two share
the wait. This only fills the per-file voice caches that `separate_voices` reads, with
the same function: whatever is not ready, or failed, it does itself afterwards, and
the result is the same as without this.
"""

import tempfile
import threading
import wave
from array import array
from pathlib import Path

from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.voices import ChunkVoices, LocalTurn
from minutes.ports.repository import MeetingId, MeetingRepository
from minutes.ports.voice_engine import VoiceEngine, VoiceEngineUnavailableError
from minutes.voices.stage import FILE_ERRORS, long_enough, separate_file

# Below this (of 32,768) the whole file, nothing was played: it would take ~20 s to
# find nobody. `separate_voices` knows better, from what Whisper heard, but later.
SILENT_PEAK = 100


class VoicesAhead:
    """A context, whose end waits for the file being done. `start` is called inside
    it: a cancel that lands while the thread starts must meet that wait too."""

    def __init__(self, repo: MeetingRepository, meeting_id: MeetingId, engine: VoiceEngine) -> None:
        self._repo = repo
        self._meeting_id = meeting_id
        self._engine = Stoppable(engine)
        self._finished = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> "VoicesAhead":
        return self

    def start(self) -> None:
        self._thread.start()

    def __exit__(self, *_: object) -> None:
        # Twice, and not `join`, which does not wait again once interrupted: a cancel
        # raises in here, and leaving then would end the process with samples of
        # people's voices still in the temp folder.
        try:
            self._stop()
        finally:
            self._stop()

    def _stop(self) -> None:
        self._engine.stopped.set()
        # Without an ident it never ran, or is only starting and will see `stopped`.
        if self._thread.ident is not None:
            self._finished.wait()

    def _run(self) -> None:
        try:
            self._separate()
        finally:
            self._finished.set()

    def _separate(self) -> None:
        try:
            if self._engine.stopped.is_set() or not self._engine.available():
                return
            with tempfile.TemporaryDirectory(prefix="minutes-ahead-") as work:
                for chunk in self._repo.audio_chunks(self._meeting_id):
                    if chunk.channel != Channel.THEM:
                        continue
                    if self._repo.load_speaker_cache(self._meeting_id, chunk) is not None:
                        continue
                    separate_ahead(self._repo, self._meeting_id, self._engine, chunk, Path(work))
        except (VoiceEngineUnavailableError, *FILE_ERRORS):
            pass  # `separate_voices` meets the same error, and says so


def separate_ahead(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    engine: "Stoppable",
    chunk: AudioChunk,
    work: Path,
) -> ChunkVoices | None:
    """One file's voices, saved for `separate_voices`; None when nothing was played."""
    wav = repo.audio_path(meeting_id, chunk)
    if not long_enough(wav) or _is_silent(wav):
        return None
    voices = separate_file(engine, wav, work, lambda _: None)
    repo.save_speaker_cache(meeting_id, chunk, voices)
    return voices


class Stoppable:
    """The engine, giving up at the first failure or once stopped. A cancel kills the
    processes of the job, which looks like a file that failed: going on would start new
    ones, or save a file without the voices it has."""

    def __init__(self, engine: VoiceEngine) -> None:
        self._engine = engine
        self.stopped = threading.Event()

    def available(self) -> bool:
        return self._engine.available()

    def diarize(self, wav: Path) -> list[LocalTurn]:
        try:
            # The file being done when Whisper ends is finished, not thrown away.
            if self.stopped.is_set():
                raise VoiceEngineUnavailableError("stopped")
            return self._engine.diarize(wav)
        except FILE_ERRORS as error:
            raise VoiceEngineUnavailableError(str(error)) from error

    def embed(self, wav: Path) -> list[float]:
        try:
            return self._engine.embed(wav)
        except FILE_ERRORS as error:
            raise VoiceEngineUnavailableError(str(error)) from error


def _is_silent(wav: Path) -> bool:
    with wave.open(str(wav)) as w:
        samples = array("h", w.readframes(w.getnframes()))
    return max(samples) < SILENT_PEAK and min(samples) > -SILENT_PEAK
