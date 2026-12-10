"""Transcript-related value types. Time is always int milliseconds on the meeting timeline."""

from dataclasses import dataclass

from minutes.domain.audio import Channel
from minutes.domain.speaker import Speaker


@dataclass(frozen=True, slots=True)
class Segment:
    """One Whisper segment, already shifted onto the meeting timeline."""

    channel: Channel
    start_ms: int
    end_ms: int
    text: str

    def __post_init__(self) -> None:
        if self.end_ms < self.start_ms:
            raise ValueError(f"segment ends ({self.end_ms}) before it starts ({self.start_ms})")


@dataclass(frozen=True, slots=True)
class ChunkTranscript:
    """The content of one `audio/<stem>.json`: what Whisper heard in one chunk."""

    language: str
    segments: tuple[Segment, ...]


@dataclass(frozen=True, slots=True)
class Turn:
    """One merged line of transcript.md. The file has no end time, so neither do we."""

    start_ms: int
    speaker: Speaker
    text: str


@dataclass(frozen=True, slots=True)
class VoiceTurn:
    """One entry of audio/speakers/turns.json: a stretch where one remote voice spoke."""

    start_ms: int
    end_ms: int
    voice: int | None  # None when the voice could not be linked to a speaker

    def __post_init__(self) -> None:
        if self.end_ms < self.start_ms:
            raise ValueError(f"voice turn ends ({self.end_ms}) before it starts ({self.start_ms})")


@dataclass(frozen=True, slots=True)
class Note:
    """One line of notes.md, typed by the user during the meeting."""

    at_ms: int
    text: str
