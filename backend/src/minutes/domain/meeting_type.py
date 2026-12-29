"""What kind of meeting it was ("planning", "1:1"). Free text: there is no fixed list, and
the types in use are the ones the meetings have (Phase 5)."""

from dataclasses import dataclass
from typing import Literal

# llm: chosen by the LLM among the types in use, or a new one;
# user: the user said it, which always wins.
TypeSource = Literal["llm", "user"]


@dataclass(frozen=True, slots=True)
class MeetingType:
    name: str
    source: TypeSource

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("a meeting type needs a name")
