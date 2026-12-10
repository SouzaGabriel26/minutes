"""transcript.md as merge.py writes it.

    # Transcript — <title>

    Started: <startedAt>

    **[HH:MM:SS] <label>:** text

Regex, not Pydantic: this is Markdown, not a JSON schema.
"""

import re
from datetime import datetime

from minutes.domain.speaker import Speaker
from minutes.domain.transcript import Turn
from minutes.formats.timestamps import format_hms, format_iso, parse_hms, parse_iso

_HEADER = "# Transcript — "
_STARTED = "Started: "
# Defined once for the line regex and the label parser. `Them (Speaker N)` is the
# pattern Theme.speakerNumber in Theme.swift relies on; `Me` is the legacy label.
_LABEL = r"You|Me|Them(?: \(Speaker [1-9][0-9]*\))?"
# Hours use [0-9]+ because merge.py's :02d prints 3 digits past 99 hours.
_LINE = re.compile(rf"\*\*\[([0-9]+:[0-9]{{2}}:[0-9]{{2}})\] ({_LABEL}):\*\* (.*)")


def format_speaker_label(speaker: Speaker) -> str:
    """`You`, `Them` or `Them (Speaker N)`."""
    if speaker.side == "you":
        return "You"
    return "Them" if speaker.number is None else f"Them (Speaker {speaker.number})"


def parse_speaker_label(label: str) -> Speaker:
    """`You`, `Me`, `Them`, `Them (Speaker N)` -> Speaker.

    Transcripts made before voice separation say `Me`. It maps to You, so
    writing it back produces `You`: that lossiness is accepted."""
    if re.fullmatch(_LABEL, label) is None:
        raise ValueError(f"invalid speaker label: {label!r}")
    if label in ("You", "Me"):
        return Speaker.you()
    number = re.search(r"[0-9]+", label)
    return Speaker.them(int(number.group()) if number else None)


def encode_transcript(title: str, started_at: datetime, turns: list[Turn]) -> str:
    # `Started:` is normalised to UTC with a `Z` suffix; merge.py copies the raw
    # meta.json string, which Swift always writes in that same form.
    lines = [f"{_HEADER}{title}", "", f"{_STARTED}{format_iso(started_at)}", ""]
    for turn in turns:
        lines.append(
            f"**[{format_hms(turn.start_ms)}] {format_speaker_label(turn.speaker)}:** {turn.text}"
        )
        lines.append("")
    return "\n".join(lines)


def decode_transcript(text: str) -> tuple[str, datetime, list[Turn]]:
    """Returns (title, started_at, turns). Raises ValueError on a malformed file."""
    lines = text.split("\n")
    if len(lines) < 3 or not lines[0].startswith(_HEADER) or lines[1] != "":
        raise ValueError("transcript.md must start with '# Transcript — <title>' and a blank line")
    if not lines[2].startswith(_STARTED):
        raise ValueError("transcript.md is missing its 'Started:' line")
    title = lines[0][len(_HEADER) :]
    started_at = parse_iso(lines[2][len(_STARTED) :])

    turns: list[Turn] = []
    for line in lines[3:]:
        if not line:
            continue
        match = _LINE.fullmatch(line)
        if match is None:
            raise ValueError(f"malformed transcript line: {line!r}")
        turns.append(
            Turn(parse_hms(match.group(1)), parse_speaker_label(match.group(2)), match.group(3))
        )
    return title, started_at, turns
