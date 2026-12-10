"""Who said a transcript line. How it is written in files lives in `minutes.formats`."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Speaker:
    """ "You" (the microphone) or "Them" (system audio), optionally numbered
    when voice separation found more than one remote voice."""

    side: Literal["you", "them"]
    number: int | None = None  # only for "them"; 1-based

    def __post_init__(self) -> None:
        # Type hints are not enforced at runtime, so check the Literal by hand.
        if self.side not in ("you", "them"):
            raise ValueError(f"invalid speaker side {self.side!r}")
        if self.number is not None and (self.side != "them" or self.number < 1):
            raise ValueError(f"invalid speaker number {self.number!r} for side {self.side!r}")

    @classmethod
    def you(cls) -> "Speaker":
        return cls("you")

    @classmethod
    def them(cls, number: int | None = None) -> "Speaker":
        return cls("them", number)
