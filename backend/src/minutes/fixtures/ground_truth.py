"""Checks that a script is consistent and that its ground truth is really said.

The schema proves the shape; these checks prove the meaning: every reference
points at something that exists, and every decision and action item quotes the
turn that states it. A gold item the speakers never say would make every eval
that uses it wrong, so a script with problems is never written.
"""

import re
import unicodedata
from collections import Counter

from minutes.domain.script import MeetingScript


def problems(script: MeetingScript) -> list[str]:
    """Every problem found, in a form an LLM can act on. Empty means valid."""
    found: list[str] = []
    people = [p.id for p in script.participants]
    turn_ids = [t.id for t in script.turns]
    text_of = {t.id: t.text for t in script.turns}

    found += [f"participant id {d!r} is used twice" for d in _duplicates(people)]
    found += [f"turn id {d!r} is used twice" for d in _duplicates(turn_ids)]
    if script.you not in people:
        found.append(f"you={script.you!r} is not a participant")

    for i, turn in enumerate(script.turns, start=1):
        if turn.id != f"t{i}":
            found.append(f"turn #{i} has id {turn.id!r}; ids must be t1, t2, ... in order")
        if turn.speaker not in people:
            found.append(f"turn {turn.id}: speaker {turn.speaker!r} is not a participant")
    if script.turns and script.turns[0].overlaps_previous:
        found.append("the first turn cannot overlap a previous one")
    speakers = {t.speaker for t in script.turns}
    found += [f"participant {p!r} never speaks" for p in people if p not in speakers]

    for note in script.notes:
        if note.after_turn not in text_of:
            found.append(f"note {note.text!r}: unknown turn {note.after_turn!r}")

    for d in script.decisions:
        found += _quote_problems(f"decision {d.text!r}", d.turn, d.quote, text_of)
    for a in script.action_items:
        label = f"action item {a.task!r}"
        if a.owner not in people:
            found.append(f"{label}: owner {a.owner!r} is not a participant")
        if a.due is not None and a.due < script.date:
            found.append(f"{label}: due {a.due} is before the meeting ({script.date})")
        found += _quote_problems(label, a.turn, a.quote, text_of)
    return found


def normalize(text: str) -> str:
    """Case, accents, punctuation and spacing do not count when matching a quote,
    so "Fechado, então!" matches "fechado entao". The words must still match."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    letters = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w]+", " ", letters).split())


def _quote_problems(label: str, turn: str, quote: str, text_of: dict[str, str]) -> list[str]:
    if turn not in text_of:
        return [f"{label}: unknown turn {turn!r}"]
    if not normalize(quote) or normalize(quote) not in normalize(text_of[turn]):
        return [f"{label}: quote {quote!r} is not in the text of turn {turn}"]
    return []


def _duplicates(ids: list[str]) -> list[str]:
    return [i for i, n in Counter(ids).items() if n > 1]
