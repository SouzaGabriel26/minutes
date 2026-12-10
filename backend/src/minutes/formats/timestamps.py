"""Shared time helpers: ms <-> "HH:MM:SS" and the ISO 8601 shape Swift writes."""

import re
from datetime import UTC, datetime

_HMS = re.compile(r"([0-9]+):([0-5][0-9]):([0-5][0-9])")


def format_hms(ms: int) -> str:
    """Whole seconds (floored), hours padded to 2 digits but allowed to grow, like merge.py."""
    s = ms // 1000
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def parse_hms(text: str) -> int:
    match = _HMS.fullmatch(text)
    if match is None:
        raise ValueError(f"invalid HH:MM:SS timestamp: {text!r}")
    hours, minutes, seconds = (int(g) for g in match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000


def format_iso(moment: datetime) -> str:
    """`2026-11-05T17:00:00Z`: what Swift's `Date.ISO8601Format()` emits (UTC, whole seconds)."""
    if moment.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str) -> datetime:
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"invalid ISO 8601 timestamp: {text!r}") from None
    if moment.tzinfo is None:
        raise ValueError(f"ISO 8601 timestamp has no timezone: {text!r}")
    return moment
