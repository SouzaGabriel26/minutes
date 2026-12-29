"""The agent's decision as JSON: the tool calls for its next step, or none to answer.

The descriptions reach the model with the schema, so they are part of the prompt. The
limits on numbers are applied in code (`rag/tools.py`), not here: a call that asks for
too much is worth cutting, not failing.
"""

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.chat import ListMeetings, ReadAround, ReadSummary, SearchPassages, ToolCall
from minutes.domain.chunk import ChunkKind

Since = Annotated[date | None, Field(description="From this day on (YYYY-MM-DD).")]
Until = Annotated[date | None, Field(description="Up to this day, included (YYYY-MM-DD).")]


class _Model(BaseModel):
    # Not strict: dates and kinds come as text.
    model_config = ConfigDict(extra="forbid")


class ListMeetingsJson(_Model):
    """Counts and lists meetings, also the ones that cannot be searched."""

    tool: Literal["list_meetings"]
    since: Since = None
    until: Until = None
    person: Annotated[str | None, Field(description="Only meetings this person was in.")] = None
    summarized: Annotated[
        bool | None, Field(description="true: only with a summary; false: only without.")
    ] = None

    def call(self) -> ToolCall:
        return ListMeetings(self.since, self.until, _text(self.person), self.summarized)


class SearchPassagesJson(_Model):
    """Finds passages by meaning and by exact words."""

    tool: Literal["search_passages"]
    text: Annotated[str, Field(description="What to look for, in the words the meeting would use.")]
    meeting_id: Annotated[str | None, Field(description="Only this meeting's id.")] = None
    person: Annotated[
        str | None,
        Field(
            description="Only what this person said or has to do. "
            '"me" is the user. Leaves out notes and summaries.'
        ),
    ] = None
    kinds: Annotated[list[ChunkKind], Field(description="Only these kinds. Empty: any.")] = []
    since: Since = None
    until: Until = None

    def call(self) -> ToolCall:
        return SearchPassages(
            self.text,
            _text(self.meeting_id),
            _text(self.person),
            frozenset(self.kinds),
            self.since,
            self.until,
        )


class ReadAroundJson(_Model):
    """Reads what was said right before and after something already found."""

    tool: Literal["read_around"]
    source: Annotated[
        int, Field(description="The [n] of a passage, or of a meeting to read from its start.")
    ]
    before: Annotated[int, Field(description="How many passages before it, 0 to 5.")] = 0
    after: Annotated[int, Field(description="How many passages after it, 0 to 5.")] = 2

    def call(self) -> ToolCall:
        return ReadAround(self.source, self.before, self.after)


class ReadSummaryJson(_Model):
    """Reads a meeting's whole summary and everybody's action items."""

    tool: Literal["read_summary"]
    meeting_id: str

    def call(self) -> ToolCall:
        return ReadSummary(self.meeting_id)


class DecisionJson(_Model):
    calls: Annotated[
        list[ListMeetingsJson | SearchPassagesJson | ReadAroundJson | ReadSummaryJson],
        Field(description="Tools to run now, at the same time. Empty: answer."),
    ]


def decision_schema() -> dict[str, Any]:
    return DecisionJson.model_json_schema()


def decode_decision(text: str) -> tuple[ToolCall, ...]:
    """Raises ValueError."""
    return tuple(c.call() for c in DecisionJson.model_validate_json(text).calls)


def _text(value: str | None) -> str | None:
    return value.strip() or None if value else None
