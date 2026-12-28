"""A saved conversation with the meetings (Phase 5): what the app shows, whole, and the
digest that stands for its older part when the model reads it."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from minutes.domain.chat import Digest, MeetingState
from minutes.domain.chunk import ChunkKind


class Status(StrEnum):
    ANSWERING = "answering"
    DONE = "done"
    STOPPED = "stopped"  # by the user, or cut when the server ended
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class SavedSource:
    """What an answer cited, as it was then: the meeting may change or go away later."""

    number: int
    meeting_id: str
    title: str
    state: MeetingState
    text: str
    kind: ChunkKind | None = None
    start_ms: int | None = None


@dataclass(frozen=True, slots=True)
class Exchange:
    """A question and its answer."""

    id: str
    question: str
    asked_at: datetime
    status: Status = Status.ANSWERING
    steps: tuple[str, ...] = ()  # in words for the user
    text: str = ""
    outcome: str | None = None
    sources: tuple[SavedSource, ...] = ()
    error: str | None = None
    no_index: bool | None = None


@dataclass(frozen=True, slots=True)
class Compacted:
    """The digest of every exchange up to `through`, that one included."""

    through: str
    digest: Digest


@dataclass(frozen=True, slots=True)
class Usage:
    """For the user to see how full a conversation is and what it cost."""

    context_tokens: int  # what the next question sends of it, estimated
    context_limit: int  # past it, the older part is compacted
    spent_tokens: int  # by every call made for it, as the provider counted them


@dataclass(frozen=True, slots=True)
class Conversation:
    id: str
    exchanges: tuple[Exchange, ...] = ()  # oldest first; compacting removes none
    meeting_id: str | None = None  # the meeting whose chat it is; None: every meeting
    compacted: Compacted | None = None
    usage: Usage | None = None  # None until an answer ends in this version
