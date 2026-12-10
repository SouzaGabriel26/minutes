from datetime import UTC, datetime, timedelta, timezone

import pytest

from minutes.formats.timestamps import format_hms, format_iso, parse_hms, parse_iso

START = datetime(2026, 11, 5, 17, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("ms", "text"),
    [(0, "00:00:00"), (1999, "00:00:01"), (61_000, "00:01:01"), (3_661_000, "01:01:01"),
     (100 * 3600 * 1000, "100:00:00")],
)  # fmt: skip
def test_format_hms(ms: int, text: str) -> None:
    assert format_hms(ms) == text


@pytest.mark.parametrize("text", ["", "1:2:3", "00:60:00", "00:00:60", "aa:00:00", "00:00"])
def test_parse_hms_rejects(text: str) -> None:
    with pytest.raises(ValueError):
        parse_hms(text)


def test_parse_hms_roundtrip_past_99_hours() -> None:
    assert parse_hms("100:00:05") == (100 * 3600 + 5) * 1000


def test_iso_shape_matches_swift() -> None:
    assert format_iso(START) == "2026-11-05T17:00:00Z"
    assert parse_iso("2026-11-05T17:00:00Z") == START


def test_format_iso_converts_to_utc() -> None:
    local = datetime(2026, 11, 5, 14, 0, 0, tzinfo=timezone(timedelta(hours=-3)))
    assert format_iso(local) == "2026-11-05T17:00:00Z"


@pytest.mark.parametrize("text", ["nope", "2026-11-05T17:00:00"])
def test_parse_iso_rejects(text: str) -> None:
    with pytest.raises(ValueError):
        parse_iso(text)


def test_format_iso_rejects_naive() -> None:
    with pytest.raises(ValueError):
        format_iso(datetime(2026, 11, 5, 17, 0, 0))  # noqa: DTZ001
