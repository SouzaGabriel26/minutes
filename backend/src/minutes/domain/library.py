"""The question dataset (#119): a library of connected meetings and questions about
them, each with the answer expected and the passages that hold it. The retrieval
and answer evals of Phase 5 score against it.

A passage points at a meeting's own files by time and quote, never at a chunk, so
changing how meetings are chunked leaves the dataset valid.
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Literal

# Where a passage is, named as the kinds of chunk in the PRD (#26).
PassageSource = Literal["speech", "note", "summary", "action_item"]


class QuestionKind(StrEnum):
    """What it takes to answer. The kind also says what a right answer looks like:
    see `LISTING` and `UNANSWERED`."""

    COUNT = "count"  # counting meetings, in code
    MEETING_TYPE = "meeting_type"  # which meetings were of a type
    FIND_THEN_SEARCH = "find_then_search"  # find the meeting, then search inside it
    READ_AFTER = "read_after"  # find a passage, then read what follows
    BY_SPEAKER = "by_speaker"  # what one person said
    ACTION_ITEMS = "action_items"  # what was left to do
    DECISION = "decision"  # what was decided, and whether it changed later
    TASK = "task"  # work made from the meetings, such as a follow-up email
    NOT_FOUND = "not_found"  # the meetings in scope do not say
    OFF_TOPIC = "off_topic"  # general knowledge: refused
    NO_SUMMARY = "no_summary"  # about a meeting that cannot be searched yet


# Answered with a set of meetings, chosen by the question's filter.
LISTING = frozenset({QuestionKind.COUNT, QuestionKind.MEETING_TYPE})
# The right answer is to say why there is none.
UNANSWERED = frozenset({QuestionKind.NOT_FOUND, QuestionKind.OFF_TOPIC, QuestionKind.NO_SUMMARY})


@dataclass(frozen=True, slots=True)
class Passage:
    meeting: str  # LibraryMeeting.id
    source: PassageSource
    # The start of the transcript line or note; for a summary topic, a highlight or an
    # action item, the time of its evidence.
    at_ms: int
    quote: str  # words copied from it


@dataclass(frozen=True, slots=True)
class Fact:
    """One thing a right answer says. Any one of its passages is enough to know it:
    the same fact is often in the speech, a note and the summary."""

    text: str
    passages: tuple[Passage, ...]


@dataclass(frozen=True, slots=True)
class MeetingFilter:
    """The meetings a listing question is about. Dates are inclusive and are days
    where the question is asked, not UTC days. None means any."""

    from_date: date | None = None
    to_date: date | None = None
    type: str | None = None
    person: str | None = None
    summarized: bool | None = None


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    kind: QuestionKind
    language: Literal["pt", "en"]
    scope: str | None  # the meeting whose chat it is asked in; None for the home chat
    text: str
    answer: str  # what a right answer says, for the LLM judge
    facts: tuple[Fact, ...] = ()
    # Listing questions: exactly the meetings that match `filter`.
    # NO_SUMMARY: the meeting the user has to summarize first.
    meetings: tuple[str, ...] = ()
    filter: MeetingFilter | None = None


@dataclass(frozen=True, slots=True)
class LibraryMeeting:
    id: str  # its folder name
    type: str  # the type a person would give it, e.g. "planning"


@dataclass(frozen=True, slots=True)
class Library:
    # When every question is asked, so "this week" means something. Its UTC offset is
    # the user's.
    asked_at: datetime
    meetings: tuple[LibraryMeeting, ...]
    questions: tuple[Question, ...]
