"""Who each transcript label is: the names the app shows instead of
`Them (Speaker N)`, saved in the meeting's speakers.json.

transcript.md keeps its labels; a name is laid over a label, so renaming someone
never rewrites the transcript.
"""

from dataclasses import dataclass
from typing import Literal

# attendee: the only remote attendee left for the only remote label (no doubt);
# inferred: the summary read it in the transcript or the notes, with a checked quote;
# user: the user said who it is, which always wins.
NameSource = Literal["attendee", "inferred", "user"]


@dataclass(frozen=True, slots=True)
class SpeakerName:
    label: str  # as in transcript.md, e.g. "Them (Speaker 2)"
    name: str
    source: NameSource
    score: float  # 0-1, how sure the name is; user and attendee names are 1
    shown: bool  # score at or above the threshold: the app shows the name

    def __post_init__(self) -> None:
        if not self.label.strip() or not self.name.strip():
            raise ValueError("a speaker name needs a label and a name")
        if not 0 <= self.score <= 1:
            raise ValueError(f"score out of range: {self.score}")
