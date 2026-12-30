"""Where meetings live: the `MeetingRepository` port and the values it returns.

The core asks a repository for meetings and hands it outputs to save; it never
builds a path. Today the only adapter is the local folder layout the Swift app
records into (`minutes.adapters.local_folder`); a cloud adapter (Phase 6) would
implement the same protocol.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from minutes.domain.ahead import HeardAhead
from minutes.domain.audio import AudioChunk
from minutes.domain.meeting import Meeting
from minutes.domain.meeting_type import MeetingType
from minutes.domain.speakers import SpeakerName
from minutes.domain.summary import StructuredSummary, Summary
from minutes.domain.transcript import ChunkTranscript, Note, Turn, VoiceTurn
from minutes.domain.voices import ChunkVoices

# A meeting's stable name inside its repository: the folder name for the local adapter
# (`2026-11-05 17-00 Weekly sync`). Opaque to the core.
MeetingId = str


class MeetingNotFoundError(LookupError):
    """No meeting with that id (no folder, or a folder without meta.json)."""


@dataclass(frozen=True, slots=True)
class MeetingEntry:
    """One row of `list_meetings`. Exactly one of `meeting` and `error` is set:
    a meeting whose meta.json can't be read is still listed, with the reason,
    so one odd file neither hides it nor breaks the whole listing."""

    id: MeetingId
    meeting: Meeting | None
    error: str | None = None

    def __post_init__(self) -> None:
        if (self.meeting is None) == (self.error is None):
            raise ValueError("a MeetingEntry has either a meeting or an error")


@dataclass(frozen=True, slots=True)
class StoredMeeting:
    """Everything `load` reads. `None` means the file does not exist yet
    (not transcribed, not summarized, no notes taken)."""

    id: MeetingId
    meeting: Meeting
    # Sorted by channel, then numeric offset (`chunk_sort_key`), like transcribe.py.
    audio: tuple[AudioChunk, ...]
    # File names of `*.wav.broken` chunks that repair_wav.py could not read.
    # They are never transcribed; listed so a caller can report them.
    broken_audio: tuple[str, ...]
    notes: tuple[Note, ...] | None
    transcript: tuple[Turn, ...] | None
    summary: Summary | None


class MeetingRepository(Protocol):
    """Reads and writes meetings. Every write is atomic: a reader (or a job
    cancelled mid-write) sees the old file or the new one, never a partial one.

    Reads raise `MeetingNotFoundError` for an unknown id and `ValueError` for a
    file that exists but is malformed."""

    def list_meetings(self) -> list[MeetingEntry]:
        """Newest first; entries with an unreadable meta.json come last."""
        ...

    def load(self, meeting_id: MeetingId) -> StoredMeeting: ...

    def audio_path(self, meeting_id: MeetingId, chunk: AudioChunk) -> Path:
        """A local file whisper.cpp can open. A remote adapter would download it first."""
        ...

    # --- audio preparation (repair and echo removal rewrite chunks in place) ---

    def audio_chunks(self, meeting_id: MeetingId) -> tuple[AudioChunk, ...]:
        """`load(...).audio` without reading anything else, so an odd notes.md or
        transcript.md never stops the audio stages (the scripts only glob audio/)."""
        ...

    def set_aside_broken_audio(self, meeting_id: MeetingId, chunk: AudioChunk) -> None:
        """Rename a chunk no WAV reader can open to `*.wav.broken`, so it is never
        transcribed but stays listed in `broken_audio`."""
        ...

    def original_audio_path(self, meeting_id: MeetingId, chunk: AudioChunk) -> Path | None:
        """The unprocessed recording `keep_original_audio` kept, if any."""
        ...

    def keep_original_audio(self, meeting_id: MeetingId, chunk: AudioChunk) -> None:
        """Copy the chunk aside before it is first replaced, so re-running starts
        from the recording again. Atomic, like every write."""
        ...

    def restore_original_audio(self, meeting_id: MeetingId, chunk: AudioChunk) -> None:
        """Move the kept recording back over the chunk (a later run undid a change)."""
        ...

    def replace_audio(
        self, meeting_id: MeetingId, chunk: AudioChunk, write: Callable[[Path], None]
    ) -> None:
        """`write(temp)` writes the new audio to a temp file, which then replaces
        the chunk atomically."""
        ...

    def discard_audio_temps(self, meeting_id: MeetingId) -> None:
        """Delete the temp files of audio writes a cancelled job left behind."""
        ...

    def legacy_audio(self, meeting_id: MeetingId) -> tuple[tuple[AudioChunk, Path], ...]:
        """Recordings of the first app version (`audio/<stem>.caf`), with the chunk
        each one becomes once converted."""
        ...

    def delete_legacy_audio(self, meeting_id: MeetingId, chunk: AudioChunk) -> None:
        """Delete a recording once its chunk has been written."""
        ...

    def delete_audio(self, meeting_id: MeetingId) -> None:
        """Delete every recording, the kept originals and the voiceprints, keeping the
        Whisper output and the voice turns. Only once a real transcript exists."""
        ...

    # --- transcripts and summary ---

    def transcribed_chunks(self, meeting_id: MeetingId) -> tuple[AudioChunk, ...]:
        """Chunks with a saved `ChunkTranscript`, whether or not their audio is still
        there (merge.py reads every `audio/*.json`), sorted like `audio_chunks`."""
        ...

    def load_chunk_transcript(
        self, meeting_id: MeetingId, chunk: AudioChunk
    ) -> ChunkTranscript | None: ...

    def save_chunk_transcript(
        self, meeting_id: MeetingId, chunk: AudioChunk, transcript: ChunkTranscript
    ) -> None: ...

    def load_heard_ahead(self, meeting_id: MeetingId) -> HeardAhead | None:
        """What was transcribed during the recording, if anything."""
        ...

    def save_heard_ahead(self, meeting_id: MeetingId, ahead: HeardAhead) -> None: ...

    def delete_heard_ahead(self, meeting_id: MeetingId) -> None:
        """Forget it, once it is in a transcript: the next one starts from the audio."""
        ...

    def load_voice_turns(self, meeting_id: MeetingId) -> list[VoiceTurn] | None: ...

    def save_voice_turns(self, meeting_id: MeetingId, turns: list[VoiceTurn]) -> None: ...

    def load_speaker_cache(self, meeting_id: MeetingId, chunk: AudioChunk) -> ChunkVoices | None:
        """What voice separation learned about a "them" chunk on an earlier run."""
        ...

    def save_speaker_cache(
        self, meeting_id: MeetingId, chunk: AudioChunk, voices: ChunkVoices
    ) -> None:
        """Holds voice embeddings (voiceprints): deleted with the audio."""
        ...

    def save_transcript(self, meeting_id: MeetingId, turns: list[Turn]) -> None:
        """The header (title, `Started:`) comes from the meeting's meta.json."""
        ...

    def save_summary(self, meeting_id: MeetingId, summary: Summary) -> None: ...

    def load_structured_summary(self, meeting_id: MeetingId) -> StructuredSummary | None:
        """summary.json, which `load` does not read; None when there is no summary or
        it is a free-form one."""
        ...

    def load_speaker_names(self, meeting_id: MeetingId) -> tuple[SpeakerName, ...]:
        """speakers.json; empty when there is none yet."""
        ...

    def save_speaker_names(self, meeting_id: MeetingId, names: tuple[SpeakerName, ...]) -> None: ...

    def load_type(self, meeting_id: MeetingId) -> MeetingType | None:
        """type.json; None when there is none yet."""
        ...

    def save_type(self, meeting_id: MeetingId, type: MeetingType) -> None: ...
