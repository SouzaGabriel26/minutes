"""notes.md as the Swift app writes it (`saveNotes` in MeetingSession.swift).

    # Notes — <title>

    - [HH:MM:SS] text

The note field accepts inner newlines and `saveNotes` writes them raw, so a note
can span several lines (and contain blank lines).
"""

import re

from minutes.domain.transcript import Note
from minutes.formats.timestamps import format_hms, parse_hms

_HEADER = "# Notes — "
_LINE = re.compile(r"- \[([0-9]+:[0-9]{2}:[0-9]{2})\] (.*)")


def encode_notes(title: str, notes: list[Note]) -> str:
    return f"{_HEADER}{title}\n\n" + "".join(f"- [{format_hms(n.at_ms)}] {n.text}\n" for n in notes)


def decode_notes(text: str) -> tuple[str, list[Note]]:
    """Returns (title, notes). Raises ValueError on a malformed file.

    A line that does not start a note continues the previous one. Blank lines are
    kept only when more text follows, because the app trims note ends, so
    trailing blanks are never part of a note. Limit: a continuation line that
    itself looks like `- [HH:MM:SS] ...` is read as a new note; the file cannot
    tell them apart."""
    lines = text.split("\n")
    if len(lines) < 2 or not lines[0].startswith(_HEADER) or lines[1] != "":
        raise ValueError("notes.md must start with '# Notes — <title>' and a blank line")
    starts: list[int] = []
    bodies: list[str] = []
    blanks = 0  # blank lines seen since the last text line, kept only if text follows
    for line in lines[2:]:
        if not line:
            blanks += 1
            continue
        match = _LINE.fullmatch(line)
        if match is not None:
            starts.append(parse_hms(match.group(1)))
            bodies.append(match.group(2))
        elif bodies:
            bodies[-1] += "\n" * (blanks + 1) + line
        else:
            raise ValueError(f"malformed note line: {line!r}")
        blanks = 0
    return lines[0][len(_HEADER) :], [Note(s, b) for s, b in zip(starts, bodies, strict=True)]
