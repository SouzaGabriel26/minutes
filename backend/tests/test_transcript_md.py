from datetime import UTC, datetime

import pytest

from minutes.domain.speaker import Speaker
from minutes.domain.transcript import Turn
from minutes.formats.transcript_md import (
    decode_transcript,
    encode_transcript,
    format_speaker_label,
    parse_speaker_label,
)

START = datetime(2026, 11, 5, 17, 0, 0, tzinfo=UTC)


# Written by hand from reading merge.py's `main`: header, blank, Started, blank,
# then each turn followed by a blank line, joined with "\n".
TRANSCRIPT = (
    "# Transcript — Weekly sync\n"
    "\n"
    "Started: 2026-11-05T17:00:00Z\n"
    "\n"
    "**[00:00:05] You:** Hello everyone.\n"
    "\n"
    "**[00:01:10] Them (Speaker 1):** Hi, thanks for joining.\n"
    "\n"
    "**[00:01:30] Them (Speaker 2):** Olá, tudo bem?\n"
    "\n"
    "**[01:02:03] Them:** One voice only.\n"
)
TRANSCRIPT_TURNS = [
    Turn(5000, Speaker.you(), "Hello everyone."),
    Turn(70_000, Speaker.them(1), "Hi, thanks for joining."),
    Turn(90_000, Speaker.them(2), "Olá, tudo bem?"),
    Turn(3_723_000, Speaker.them(), "One voice only."),
]


def test_encode_transcript_is_byte_exact() -> None:
    assert encode_transcript("Weekly sync", START, TRANSCRIPT_TURNS) == TRANSCRIPT


def test_transcript_roundtrip() -> None:
    title, started_at, turns = decode_transcript(TRANSCRIPT)
    assert (title, started_at, turns) == ("Weekly sync", START, TRANSCRIPT_TURNS)
    assert encode_transcript(title, started_at, turns) == TRANSCRIPT


def test_empty_transcript() -> None:
    text = encode_transcript("Empty", START, [])
    assert text == "# Transcript — Empty\n\nStarted: 2026-11-05T17:00:00Z\n"
    assert decode_transcript(text) == ("Empty", START, [])


def test_legacy_me_label_reads_as_you() -> None:
    text = "# Transcript — Old\n\nStarted: 2026-11-05T17:00:00Z\n\n**[00:00:01] Me:** hi\n"
    _, _, turns = decode_transcript(text)
    assert turns == [Turn(1000, Speaker.you(), "hi")]
    assert "**[00:00:01] You:** hi" in encode_transcript("Old", START, turns)  # lossy by design


def test_hours_past_99_parse() -> None:
    turns = [Turn((100 * 3600 + 1) * 1000, Speaker.you(), "late")]
    text = encode_transcript("Long", START, turns)
    assert "**[100:00:01] You:** late" in text
    assert decode_transcript(text)[2] == turns


@pytest.mark.parametrize(
    ("label", "speaker"),
    [("You", Speaker.you()), ("Me", Speaker.you()), ("Them", Speaker.them()),
     ("Them (Speaker 12)", Speaker.them(12))],
)  # fmt: skip
def test_parse_speaker_label(label: str, speaker: Speaker) -> None:
    assert parse_speaker_label(label) == speaker


@pytest.mark.parametrize(
    "label", ["", "Them (Speaker 0)", "Me (Speaker 1)", "Them (Speaker x)", "Bob"]
)
def test_parse_speaker_label_rejects(label: str) -> None:
    with pytest.raises(ValueError):
        parse_speaker_label(label)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "# Transcript — x\n",
        "# Transcript — x\n\nStarted: 2026-11-05T17:00:00Z\n\nnot a turn\n",
        "# Transcript — x\n\nStarted: yesterday\n",
        "# Transcript — x\n\nStarted: 2026-11-05T17:00:00Z\n\n**[00:00:01] Bob:** hi\n",
        "# Transcript — x\n\nStarted: 2026-11-05T17:00:00Z\n\n**[00:99:01] You:** hi\n",
        "# Notes — x\n\nStarted: 2026-11-05T17:00:00Z\n",
    ],
)
def test_transcript_rejects_malformed(text: str) -> None:
    with pytest.raises(ValueError):
        decode_transcript(text)


@pytest.mark.parametrize(
    ("speaker", "label"),
    [
        (Speaker.you(), "You"),
        (Speaker.them(), "Them"),
        (Speaker.them(2), "Them (Speaker 2)"),
    ],
)
def test_format_speaker_label(speaker: Speaker, label: str) -> None:
    assert format_speaker_label(speaker) == label
    assert parse_speaker_label(label) == speaker
