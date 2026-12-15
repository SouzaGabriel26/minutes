import json
from datetime import UTC, datetime

import pytest

from minutes.domain.meeting import Meeting
from minutes.formats.meta_json import decode_meta, encode_meta

START = datetime(2026, 11, 5, 17, 0, 0, tzinfo=UTC)


META_FULL = """{
  "title": "Weekly sync",
  "startedAt": "2026-11-05T17:00:00Z",
  "language": "pt",
  "endedAt": "2026-11-05T17:45:30Z"
}"""
META_OPEN = '{"title": "Crashed", "startedAt": "2026-11-05T17:00:00Z", "language": "auto"}'


def test_meta_with_ended_at() -> None:
    meeting = decode_meta(META_FULL)
    assert meeting == Meeting(
        "Weekly sync", START, "pt", datetime(2026, 11, 5, 17, 45, 30, tzinfo=UTC)
    )
    assert json.loads(encode_meta(meeting)) == json.loads(META_FULL)


# What JSONSerialization really writes: space before the colon, escaped "/", any key order.
META_SWIFT = (
    "{\n"
    '  "language" : "pt",\n'
    '  "title" : "A\\/B \u2014 Reuni\u00e3o \\"x\\"",\n'
    '  "startedAt" : "2026-11-05T17:00:00Z"\n'
    "}"
)


def test_meta_decodes_swift_json_serialization_shape() -> None:
    meeting = decode_meta(META_SWIFT)
    assert meeting == Meeting('A/B \u2014 Reuni\u00e3o "x"', START, "pt")
    assert decode_meta(encode_meta(meeting)) == meeting


def test_meta_without_ended_at() -> None:
    meeting = decode_meta(META_OPEN)
    assert meeting.ended_at is None
    assert "endedAt" not in encode_meta(meeting)
    assert decode_meta(encode_meta(meeting)) == meeting


def test_meta_keeps_unicode_title() -> None:
    meeting = Meeting("Reunião — planejamento", START, "pt")
    assert decode_meta(encode_meta(meeting)) == meeting
    assert "Reunião" in encode_meta(meeting)


def test_meta_with_attendees() -> None:
    meeting = Meeting("Sync", START, "en", attendees=("Ana Lima", "Bruno"))
    text = encode_meta(meeting)
    assert json.loads(text)["attendees"] == ["Ana Lima", "Bruno"]
    assert decode_meta(text) == meeting


def test_meta_without_attendees_omits_the_key() -> None:
    meeting = decode_meta(META_OPEN)
    assert meeting.attendees == ()
    assert "attendees" not in encode_meta(meeting)


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"title": "x", "language": "en"}',
        '{"title": "x", "startedAt": "2026-11-05T17:00:00Z", "language": "fr"}',
        '{"title": "x", "startedAt": "2026-11-05T17:00:00", "language": "en"}',
        '{"title": "x", "startedAt": 1762362000, "language": "en"}',
        '{"title": "x", "startedAt": "2026-11-05T17:00:00Z", "language": "en", "attendees": "Ana"}',
        '{"title": "x", "startedAt": "2026-11-05T17:00:00Z", "language": "en", "attendees": [""]}',
    ],
)
def test_meta_rejects_malformed(text: str) -> None:
    with pytest.raises(ValueError):
        decode_meta(text)
