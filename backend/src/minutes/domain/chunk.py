"""A piece of a meeting that search finds and an answer cites (Phase 5).

Not to be confused with `AudioChunk`, one recorded file of a meeting.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ChunkKind(StrEnum):
    """Who the words belong to, so an answer never takes one for another."""

    SPEECH = "speech"  # said in the meeting
    NOTE = "note"  # typed by the user, said by nobody
    SUMMARY = "summary"  # written by the LLM about the meeting
    ACTION_ITEM = "action_item"  # written by the LLM, with an owner


@dataclass(frozen=True, slots=True)
class ChunkSpeaker:
    """A person a chunk belongs to. `label` is the transcript's ("You",
    "Them (Speaker 2)"), None when the summary names an owner no label is known
    for. `name` is None while nobody knows who the label is."""

    label: str | None
    name: str | None

    def __post_init__(self) -> None:
        given = [text for text in (self.label, self.name) if text is not None]
        if not given or not all(text.strip() for text in given):
            raise ValueError("a chunk speaker needs a label or a name, not blank")


@dataclass(frozen=True, slots=True)
class MeetingChunk:
    """Text plus everything search filters on or an answer shows about it. Who took part
    is the meeting's (`Meeting.attendees`), looked up by `meeting_id`."""

    kind: ChunkKind
    text: str
    meeting_id: str
    title: str
    started_at: datetime  # the meeting's, timezone-aware
    # Who said a speech chunk or owns an action item. Empty for notes and summary
    # topics, which nobody said.
    speakers: tuple[ChunkSpeaker, ...]
    # Milliseconds on the meeting timeline. None when the text is about no single
    # moment: the TL;DR, and a highlight the transcript does not cover. A note, topic
    # or action item has one moment, so both are equal.
    start_ms: int | None
    end_ms: int | None
    # A sentence by the LLM on what the chunk is about. Only search reads it: nobody in the
    # meeting said or wrote it, so it is never quoted.
    context: str = ""

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("a chunk needs text")
        if (self.start_ms is None) != (self.end_ms is None):
            raise ValueError("start_ms and end_ms are set together")
        if self.start_ms is not None and self.end_ms is not None and self.end_ms < self.start_ms:
            raise ValueError(f"chunk ends ({self.end_ms}) before it starts ({self.start_ms})")
