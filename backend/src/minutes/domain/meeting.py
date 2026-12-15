"""A recorded meeting, as described by its meta.json."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

# Same values the Swift app writes to meta.json ("auto" lets Whisper detect it).
Language = Literal["auto", "pt", "en"]


@dataclass(frozen=True, slots=True)
class Meeting:
    """`frozen=True` makes instances immutable (like `readonly` in TS);
    `slots=True` stores fields without a per-instance dict (less memory, and
    typos in attribute names raise instead of silently creating attributes)."""

    title: str
    started_at: datetime  # timezone-aware
    language: Language
    # Missing in meetings recorded before the field existed or cut short by a crash.
    ended_at: datetime | None = None
    # Who took part, the person recording first, as the user typed them (or, later,
    # a calendar). Empty when unknown, which is every meeting recorded before the field.
    attendees: tuple[str, ...] = ()
