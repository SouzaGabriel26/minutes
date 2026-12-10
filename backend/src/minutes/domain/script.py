"""A synthetic meeting's script: who takes part, what each one says, and the
decisions and action items it contains. Fixtures are rendered from it, so it is
the ground truth every eval compares against.

Turns and items are linked by turn id, and each item carries a verbatim quote
from its turn, so a script can prove its ground truth is really said
(`minutes.fixtures.ground_truth`).
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Literal

# A script fixes its language; "auto" is a recording setting, not a language.
ScriptLanguage = Literal["pt", "en"]


class MeetingKind(StrEnum):
    ONE_ON_ONE = "one_on_one"
    DAILY = "daily"
    INTERVIEW = "interview"
    GROUP = "group"  # four or more people
    CROSSTALK = "crosstalk"  # people talk over each other


@dataclass(frozen=True, slots=True)
class Participant:
    id: str  # short slug used by turns and items, e.g. "ana"
    name: str
    role: str


@dataclass(frozen=True, slots=True)
class ScriptTurn:
    id: str  # "t1", "t2", ... in speaking order
    speaker: str  # Participant.id
    text: str
    # Starts before the previous turn ends (interruption, crosstalk).
    overlaps_previous: bool = False
    # Filled when the audio is rendered (#12); None in a freshly generated script.
    start_ms: int | None = None
    end_ms: int | None = None

    def __post_init__(self) -> None:
        if (self.start_ms is None) != (self.end_ms is None):
            raise ValueError(f"turn {self.id}: start_ms and end_ms are set together")
        if self.start_ms is not None and self.end_ms is not None:
            if self.start_ms < 0 or self.end_ms < self.start_ms:
                raise ValueError(f"turn {self.id}: invalid span {self.start_ms}-{self.end_ms}")


@dataclass(frozen=True, slots=True)
class ScriptNote:
    """A note the user ("You") types during the meeting, right after a turn.
    Rendered to notes.md with that turn's time once the audio exists."""

    after_turn: str  # ScriptTurn.id
    text: str


@dataclass(frozen=True, slots=True)
class Decision:
    text: str  # the decision in one sentence, in the meeting's language
    turn: str  # ScriptTurn.id where it is stated
    quote: str  # verbatim excerpt of that turn's text


@dataclass(frozen=True, slots=True)
class ActionItem:
    owner: str  # Participant.id
    task: str
    due: date | None  # absolute date; None when the meeting sets no deadline
    turn: str
    quote: str


@dataclass(frozen=True, slots=True)
class MeetingScript:
    id: str  # fixture folder name, e.g. "one-on-one-pt"
    kind: MeetingKind
    language: ScriptLanguage
    title: str
    date: date  # the meeting's day, so relative deadlines ("Friday") resolve
    topic: str
    you: str  # Participant.id of the person on the microphone channel
    participants: tuple[Participant, ...]
    turns: tuple[ScriptTurn, ...]
    notes: tuple[ScriptNote, ...]
    decisions: tuple[Decision, ...]
    action_items: tuple[ActionItem, ...]
