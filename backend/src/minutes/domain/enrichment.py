"""What the LLM adds to a summarized meeting so it can be found: its type and, for each
chunk, one sentence that says what the chunk is about (Phase 5).

Kept with the meeting and not only in the search index, so making the index again costs
no LLM call.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

# llm: chosen by the LLM among the types in use, or a new one;
# user: the user said it, which always wins.
TypeSource = Literal["llm", "user"]


@dataclass(frozen=True, slots=True)
class MeetingType:
    name: str  # "planning", "1:1": free text, there is no fixed list
    source: TypeSource

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("a meeting type needs a name")


@dataclass(frozen=True, slots=True)
class Enrichment:
    """`contexts` is by chunk key (`rag/chunking.py`). A chunk that changed since then has
    another key, and so no context until the meeting is enriched again."""

    type: MeetingType | None = None
    contexts: Mapping[str, str] = field(default_factory=dict)
