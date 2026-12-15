"""Checks in code that every summary item quotes the transcript.

An item whose quote is not in the transcript, near the time it gives, was invented
or misremembered by the LLM. This is the check the Decision Log (2026-11-18) relies
on instead of a second LLM call.
"""

from collections.abc import Iterator, Sequence
from dataclasses import replace

from minutes.domain.summary import Evidence, StructuredSummary
from minutes.domain.transcript import Turn
from minutes.formats.timestamps import format_hms
from minutes.text import normalize

# How far the cited time may be from the start of the line that holds the quote.
# The LLM is asked for the line's own timestamp; a minute lets it cite a neighbouring
# line of the same exchange without accepting a quote from elsewhere in the meeting.
QUOTE_WINDOW_MS = 60_000


def quote_found(evidence: Evidence, turns: Sequence[Turn]) -> bool:
    """The quote's words (case, accents and punctuation aside) appear in a row, as whole
    words, in one transcript line that starts within QUOTE_WINDOW_MS of the cited time."""
    quote = normalize(evidence.quote)
    if not quote:
        return False
    return any(
        f" {quote} " in f" {normalize(t.text)} "
        for t in turns
        if abs(t.start_ms - evidence.at_ms) <= QUOTE_WINDOW_MS
    )


def cited(summary: StructuredSummary) -> Iterator[tuple[str, Evidence]]:
    """Every piece of evidence in the summary, with a label that names its item."""
    for p in summary.speakers:
        if p.evidence is not None:
            yield f"speaker {p.label} = {p.name!r}", p.evidence
    for h in summary.highlights:
        if h.evidence is not None:
            yield f"highlight {h.heading!r}", h.evidence
    for t in summary.other_topics:
        yield f"topic {t.text!r}", t.evidence
    for a in summary.action_items:
        yield f"action item {a.owner} — {a.task!r}", a.evidence


def evidence_problems(summary: StructuredSummary, turns: Sequence[Turn]) -> list[str]:
    """One line per quote that is not found, in a form the LLM can act on. Empty means
    every quote checks out."""
    return [
        f"{label}: quote {e.quote!r} is not in a transcript line near {format_hms(e.at_ms)}"
        for label, e in cited(summary)
        if not quote_found(e, turns)
    ]


def drop_unsupported(
    summary: StructuredSummary, turns: Sequence[Turn]
) -> tuple[StructuredSummary, list[str]]:
    """The summary without the items whose quote is not found, and the problems.

    Topics and action items are dropped, and so is a speaker's name whose line does
    not show it (the role stays). A highlight answers one of the user's notes, so it
    stays, without its evidence."""
    problems = evidence_problems(summary, turns)
    if not problems:
        return summary, []

    def ok(e: Evidence) -> bool:
        return quote_found(e, turns)

    kept = replace(
        summary,
        speakers=tuple(
            p if p.evidence is None or ok(p.evidence) else replace(p, name=None, evidence=None)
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
