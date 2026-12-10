import pytest

from minutes.domain.transcript import Note
from minutes.formats.notes_md import decode_notes, encode_notes

# From saveNotes in MeetingSession.swift: "# Notes — <title>\n\n" + "- [HH:MM:SS] text\n" per note.
NOTES = "# Notes — Weekly sync\n\n- [00:00:12] Ask about budget\n- [00:30:00] Follow up: Ana\n"
NOTE_LIST = [Note(12_000, "Ask about budget"), Note(1_800_000, "Follow up: Ana")]


def test_notes_roundtrip_and_exact_format() -> None:
    assert encode_notes("Weekly sync", NOTE_LIST) == NOTES
    assert decode_notes(NOTES) == ("Weekly sync", NOTE_LIST)


def test_notes_empty() -> None:
    assert encode_notes("Weekly sync", []) == "# Notes — Weekly sync\n\n"
    assert decode_notes("# Notes — Weekly sync\n\n") == ("Weekly sync", [])


@pytest.mark.parametrize(
    "text", ["", "# Notes — x", "# Notes — x\n\n* [00:00:01] a\n", "# Notes — x\n\n- [1:2:3] a\n"]
)
def test_notes_reject_malformed(text: str) -> None:
    with pytest.raises(ValueError):
        decode_notes(text)


def test_notes_multiline_roundtrip() -> None:
    notes = [Note(5000, "line1\nline2"), Note(6000, "a\n\nb after a blank"), Note(7000, "plain")]
    text = encode_notes("T", notes)
    assert text == (
        "# Notes — T\n\n"
        "- [00:00:05] line1\nline2\n"
        "- [00:00:06] a\n\nb after a blank\n"
        "- [00:00:07] plain\n"
    )
    assert decode_notes(text) == ("T", notes)


def test_notes_continuation_before_first_note_is_rejected() -> None:
    with pytest.raises(ValueError):
        decode_notes("# Notes — x\n\nstray\n- [00:00:01] a\n")
