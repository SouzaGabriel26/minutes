"""Summary eval: how many of a fixture's action items the summary gets (recall),
and how many of the summary's action items are real (precision).

Speaker names are scored too (`names.py`): the summarizer gets the fixture's
attendees, as the app passes meta.json's, and each remote label's name is
compared with the person behind it.

The judge's match is the official one. For a structured summary, the same counts
are also made by quote in code (`quote_match`), with the items the judge missed only
for their owner and the items the quote check dropped.

- recall = ground-truth items stated by at least one summary bullet / ground-truth items;
- precision = summary bullets that state at least one ground-truth item / summary bullets.

The aggregate sums the counts over every fixture before dividing (micro average),
so a fixture with more items weighs more. The judge (`evals.judge`) does the
matching; this module only counts, so it is pure and tested without an LLM.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from minutes.domain.script import MeetingScript
from minutes.evals.ideal_transcript import ideal_files
from minutes.evals.judge import Judge, SummaryItem, action_item_ids
from minutes.evals.names import NamedLabel, NameScore, score_names
from minutes.evals.quote_match import match_by_quote
from minutes.fixtures.render import attendees_of
from minutes.formats.transcript_md import decode_transcript
from minutes.ports.summarizer import Summarizer
from minutes.summary.names import name_speakers
from minutes.summary.summarizer import remote_labels


@dataclass(frozen=True, slots=True)
class Score:
    gold: int  # ground-truth items
    items: int  # bullets in the summary's section
    matched_items: int  # bullets that state at least one ground-truth item
    found: int  # ground-truth items stated by at least one bullet

    @property
    def precision(self) -> float | None:
        return self.matched_items / self.items if self.items else None

    @property
    def recall(self) -> float | None:
        return self.found / self.gold if self.gold else None

    def __add__(self, other: "Score") -> "Score":
        return Score(
            self.gold + other.gold,
            self.items + other.items,
            self.matched_items + other.matched_items,
            self.found + other.found,
        )


ZERO = Score(0, 0, 0, 0)


@dataclass(frozen=True, slots=True)
class KindResult:
    score: Score
    missed: tuple[str, ...]  # ground-truth items no bullet states
    extra: tuple[str, ...]  # bullets that state no ground-truth item


@dataclass(frozen=True, slots=True)
class QuoteResult:
    """The extra, code-only metrics of a structured summary (Phase 2)."""

    match: KindResult  # action items matched to the ground truth by quote, owners ignored
    owner_misses: tuple[str, ...]  # gold items found by quote that the judge rejected
    dropped: int  # items that failed the quote check (removed, or highlights kept unquoted)


@dataclass(frozen=True, slots=True)
class FixtureResult:
    id: str
    action_items: KindResult
    summary: str
    judge_model: str | None
    quotes: QuoteResult | None = None  # None for a free-form summary
    names: NameScore | None = None  # None for a free-form summary
    named: tuple[NamedLabel, ...] = ()  # every remote label, its person and its name


def score_kind(items: tuple[SummaryItem, ...], gold: list[tuple[str, str]]) -> KindResult:
    """`gold` is (id, text) per ground-truth item."""
    stated = {m for item in items for m in item.matches}
    matched = [i for i in items if i.matches]
    return KindResult(
        Score(len(gold), len(items), len(matched), sum(gid in stated for gid, _ in gold)),
        missed=tuple(text for gid, text in gold if gid not in stated),
        extra=tuple(i.text for i in items if not i.matches),
    )


def evaluate(
    script: MeetingScript,
    summarizer: Summarizer,
    judge: Judge,
    transcript: Callable[[MeetingScript], tuple[str, str | None]] = ideal_files,
) -> FixtureResult:
    """Summarizes one fixture and scores it. `transcript` gives the
    (transcript.md, notes.md) the summarizer reads; by default the ideal ones."""
    transcript_md, notes_md = transcript(script)
    # The attendee list the user would type in the app, so names can be checked against it.
    attendees = attendees_of(script)
    summary = summarizer.summarize(transcript_md, notes_md, attendees)
    judgment = judge.judge(script, summary.markdown)
    names = {p.id: p.name for p in script.participants}
    ids = action_item_ids(script)
    actions = list(
        zip(
            ids,
            (f"{names.get(a.owner, a.owner)}: {a.task}" for a in script.action_items),
            strict=True,
        )
    )
    judged = score_kind(judgment.action_items, actions)
    quotes = None
    names: NameScore | None = None
    named: tuple[NamedLabel, ...] = ()
    if summary.structured is not None:
        _, _, turns = decode_transcript(transcript_md)
        speaker_names = name_speakers(remote_labels(turns), summary.structured.speakers, attendees)
        names, named = score_names(script, turns, speaker_names)
        gold_quotes = [(gid, a.quote) for gid, a in zip(ids, script.action_items, strict=True)]
        match = score_kind(match_by_quote(summary.structured.action_items, gold_quotes), actions)
        missed_by_quote = set(match.missed)
        owner_misses = tuple(m for m in judged.missed if m not in missed_by_quote)
        quotes = QuoteResult(match, owner_misses, len(summary.dropped))
    return FixtureResult(
        script.id, judged, summary.markdown, judgment.judge_model, quotes, names, named
    )


def aggregate(results: list[FixtureResult]) -> Score:
    return sum((r.action_items.score for r in results), ZERO)


def aggregate_names(results: list[FixtureResult]) -> NameScore | None:
    """Names over every fixture, or None unless every summary was structured."""
    if not results or any(r.names is None for r in results):
        return None
    return sum((r.names for r in results if r.names is not None), NameScore(0, 0, 0))


def aggregate_quotes(results: list[FixtureResult]) -> Score | None:
    """The quote match over every fixture, or None unless every summary was structured."""
    if not results or any(r.quotes is None for r in results):
        return None
    return sum((r.quotes.match.score for r in results if r.quotes is not None), ZERO)


@dataclass(frozen=True, slots=True)
class Run:
    """One eval run: what the baseline file holds."""

    created_at: datetime
    transcripts: str  # "ideal", or the folder the transcripts were read from
    judge_model: str | None
    fixtures: tuple[FixtureResult, ...]
