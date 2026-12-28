"""A question about the meetings, the tools the agent answers it with, and what it
sends back while it works (Phase 5)."""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from minutes.domain.chunk import ChunkKind

# --- the question ---


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


@dataclass(frozen=True, slots=True)
class Moment:
    """A place in a meeting. `start_ms` is None for the meeting as a whole."""

    meeting_id: str
    start_ms: int | None = None


@dataclass(frozen=True, slots=True)
class ChatTurn:
    """An earlier message. `sources` is what an answer cited, so that a follow-up such
    as "and what did she say next?" can be placed."""

    role: Role
    text: str
    sources: tuple[Moment, ...] = ()


@dataclass(frozen=True, slots=True)
class Digest:
    """What stands for the older messages of a long conversation. `[n]` in the text is
    `sources[n - 1]`, so each fact can be looked up again where it was said."""

    text: str
    sources: tuple[Moment, ...] = ()


@dataclass(frozen=True, slots=True)
class Ask:
    question: str
    meeting_id: str | None = None  # the meeting whose chat it is asked in; None: every meeting
    history: tuple[ChatTurn, ...] = ()  # oldest first, after what the digest covers
    digest: Digest | None = None
    left_out: bool = False  # messages before `history` are in neither


@dataclass(frozen=True, slots=True)
class Question:
    """What is asked of a saved conversation, which has what was said before."""

    conversation_id: str  # one that does not exist yet starts with this question
    exchange_id: str
    text: str
    meeting_id: str | None = None
    # Exchanges this one takes the place of, when one of them is the last: asking again.
    replaces: frozenset[str] = frozenset()


# --- the tools the agent can call. Dates are days where the user is, both included ---


@dataclass(frozen=True, slots=True)
class ListMeetings:
    since: date | None = None
    until: date | None = None
    person: str | None = None
    summarized: bool | None = None


@dataclass(frozen=True, slots=True)
class SearchPassages:
    text: str
    meeting_id: str | None = None
    person: str | None = None
    kinds: frozenset[ChunkKind] = frozenset()  # empty: any
    since: date | None = None
    until: date | None = None


@dataclass(frozen=True, slots=True)
class ReadAround:
    source: int  # the number of a passage or meeting an earlier call returned
    before: int
    after: int


@dataclass(frozen=True, slots=True)
class ReadSummary:
    meeting_id: str


ToolCall = ListMeetings | SearchPassages | ReadAround | ReadSummary


# --- the answer ---


class MeetingState(StrEnum):
    """Whether a meeting's content can be searched, and if not, why."""

    SEARCHABLE = "searchable"
    NOT_TRANSCRIBED = "not_transcribed"
    NOT_SUMMARIZED = "not_summarized"
    OUTDATED = "outdated"  # transcribed again after its summary
    NOT_INDEXED = "not_indexed"  # summarized, but `minutes index` has not run since
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class Source:
    """Something a tool returned, which the answer can cite: a passage, or a meeting as a
    whole (`kind` None)."""

    number: int
    meeting_id: str
    title: str
    started_at: datetime
    state: MeetingState
    text: str
    kind: ChunkKind | None = None
    start_ms: int | None = None
    end_ms: int | None = None


class Outcome(StrEnum):
    ANSWERED = "answered"
    NOT_FOUND = "not_found"  # the meetings in scope do not say
    REFUSED = "refused"  # not about the meetings


@dataclass(frozen=True, slots=True)
class Step:
    """A tool is about to run. `label` is for the user."""

    tool: str
    label: str


@dataclass(frozen=True, slots=True)
class Spent:
    """An LLM call ended. `tokens` are what it read, cached ones included, and wrote, as the
    provider counted them. A call that fails or is stopped reports nothing."""

    tokens: int


@dataclass(frozen=True, slots=True)
class TextPiece:
    text: str


@dataclass(frozen=True, slots=True)
class Answer:
    """The end. `text` is all the pieces; its `[n]` are the numbers of `sources`, each
    checked to be something a tool returned."""

    text: str
    outcome: Outcome
    sources: tuple[Source, ...]


ChatEvent = Step | Spent | TextPiece | Answer
