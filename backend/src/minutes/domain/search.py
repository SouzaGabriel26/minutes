"""What a search over the meetings asks for and what it finds (Phase 5)."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from minutes.domain.chunk import ChunkKind, MeetingChunk


class SearchMode(StrEnum):
    VECTOR = "vector"  # by meaning
    WORDS = "words"  # by exact words: names, acronyms, numbers
    HYBRID = "hybrid"  # both rankings joined


@dataclass(frozen=True, slots=True)
class SearchFilter:
    """Only chunks that match every field that is set."""

    meetings: frozenset[str] | None = None  # meeting ids; an empty set matches nothing
    kinds: frozenset[ChunkKind] | None = None
    # Who said a speech chunk or owns an action item: a name, "me", or a transcript
    # label. Notes and summary topics belong to nobody, so it leaves them out.
    person: str | None = None
    # When the meeting started: `since` included, `until` not. Timezone-aware.
    since: datetime | None = None
    until: datetime | None = None

    def __post_init__(self) -> None:
        for limit in (self.since, self.until):
            if limit is not None and limit.tzinfo is None:
                raise ValueError("a period needs timezone-aware limits")


@dataclass(frozen=True, slots=True)
class SearchHit:
    chunk: MeetingChunk
    # The chunk's place in its meeting, so a caller can read what comes around it.
    position: int
    # Higher is better. Comparable only within one search.
    score: float
