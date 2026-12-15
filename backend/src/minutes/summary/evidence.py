"""Checks in code that every summary item quotes the transcript.

An item whose quote is not in the transcript, near the time it gives, was invented
or misremembered by the LLM. This is the check the Decision Log (2026-11-18) relies
on instead of a second LLM call.
"""

from collections.abc import Iterator, Sequence
from dataclasses import replace

from minutes.domain.summary import Evidence, StructuredSummary
from minutes.domain.transcript import Note, Turn
from minutes.formats.timestamps import format_hms
from minutes.text import normalize

# How far the cited time may be from the start of the line that holds the quote.
# The LLM is asked for the line's own timestamp; a minute lets it cite a neighbouring
# line of the same exchange without accepting a quote from elsewhere in the meeting.
QUOTE_WINDOW_MS = 60_000


def quote_found(evidence: Evidence, turns: Sequence[Turn], notes: Sequence[Note] = ()) -> bool:
    """The quote's words (case, accents and punctuation aside) appear in a row, as whole
    words, in one transcript line, or one of `notes`, that starts within QUOTE_WINDOW_MS
    of the cited time."""
    quote = normalize(evidence.quote)
    if not quote:
        return False
    lines = [(t.start_ms, t.text) for t in turns] + [(n.at_ms, n.text) for n in notes]
    return any(
        f" {quote} " in f" {normalize(text)} "
        for at_ms, text in lines
        if abs(at_ms - evidence.at_ms) <= QUOTE_WINDOW_MS
    )


def cited(summary: StructuredSummary) -> Iterator[tuple[str, Evidence, bool]]:
    """Every piece of evidence in the summary, with a label that names its item and
    whether the user's notes may hold it: a note such as "Elena gets icons from Lucas"
    names a speaker as well as a transcript line does. Every other item quotes the
    transcript."""
    for p in summary.speakers:
        if p.evidence is not None:
            yield f"speaker {p.label} = {p.name!r}", p.evidence, True
    for h in summary.highlights:
        if h.evidence is not None:
            yield f"highlight {h.heading!r}", h.evidence, False
    for t in summary.other_topics:
        yield f"topic {t.text!r}", t.evidence, False
    for a in summary.action_items:
        yield f"action item {a.owner} — {a.task!r}", a.evidence, False


def evidence_problems(
    summary: StructuredSummary, turns: Sequence[Turn], notes: Sequence[Note] = ()
) -> list[str]:
    """One line per quote that is not found, in a form the LLM can act on. Empty means
    every quote checks out."""
    return [
        f"{label}: quote {e.quote!r} is not in a "
        f"{'transcript line or note' if in_notes else 'transcript line'} near {format_hms(e.at_ms)}"
        for label, e, in_notes in cited(summary)
        if not quote_found(e, turns, notes if in_notes else ())
    ]


def drop_unsupported(
    summary: StructuredSummary, turns: Sequence[Turn], notes: Sequence[Note] = ()
) -> tuple[StructuredSummary, list[str]]:
    """The summary without the items whose quote is not found, and the problems.

    Topics and action items are dropped, and so is a speaker's name whose line does
    not show it (the role stays). A highlight answers one of the user's notes, so it
    stays, without its evidence."""
    problems = evidence_problems(summary, turns, notes)
    if not problems:
        return summary, []

    def ok(e: Evidence) -> bool:
        return quote_found(e, turns)

    kept = replace(
        summary,
        speakers=tuple(
            p
            if p.evidence is None or quote_found(p.evidence, turns, notes)
            else replace(p, name=None, evidence=None, confidence=None)
            for p in summary.speakers
        ),
        highlights=tuple(
            h if h.evidence is None or ok(h.evidence) else replace(h, evidence=None)
            for h in summary.highlights
        ),
        other_topics=tuple(t for t in summary.other_topics if ok(t.evidence)),
        action_items=tuple(a for a in summary.action_items if ok(a.evidence)),
    )
    return kept, problems
