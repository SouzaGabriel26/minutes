"""A fixture's transcript and notes as a perfect transcription would write them.

The summary eval reads these by default, so its numbers measure the summary
alone; transcription errors are #13's to measure. Labels follow the pipeline:
the "you" participant is `You`, the others are `Them` when there is one remote
voice and `Them (Speaker N)` otherwise, numbered in order of first speaking.
Names never appear in labels, only in what people say, as in a real recording.

The script has no times until it is rendered, so they are estimated from word
counts; the summary prompt only uses them to place notes near what was said.
"""

from datetime import UTC, datetime, time

from minutes.domain.script import MeetingScript
from minutes.domain.speaker import Speaker
from minutes.domain.transcript import Note, Turn
from minutes.formats.notes_md import encode_notes
from minutes.formats.transcript_md import encode_transcript

MS_PER_WORD = 400  # about 150 words a minute, a usual speaking rate
PAUSE_MS = 600  # between turns
START_TIME = time(14, 0, tzinfo=UTC)  # same as a rendered fixture's startedAt


def ideal_files(script: MeetingScript) -> tuple[str, str]:
    """(transcript.md, notes.md) for the script."""
    others = list(dict.fromkeys(t.speaker for t in script.turns if t.speaker != script.you))

    def speaker(participant: str) -> Speaker:
        if participant == script.you:
            return Speaker.you()
        return Speaker.them(None if len(others) == 1 else others.index(participant) + 1)

    turns: list[Turn] = []
    ends: dict[str, int] = {}
    at = 0
    for turn in script.turns:
        turns.append(Turn(at, speaker(turn.speaker), turn.text))
        at += len(turn.text.split()) * MS_PER_WORD
        ends[turn.id] = at
        at += PAUSE_MS
    notes = [Note(ends[n.after_turn], n.text) for n in script.notes]
    started = datetime.combine(script.date, START_TIME)
    return encode_transcript(script.title, started, turns), encode_notes(script.title, notes)
