"""Summary eval: how many of a fixture's action items the summary gets (recall),
and how many of the summary's action items are real (precision).

Speaker names are scored too (`names.py`): the summarizer gets the fixture's
attendees, as the app passes meta.json's, and each remote label's name is
compared with the person behind it.

For a structured summary the action items are also matched by quote in code
(`quote_match`): by quote alone, and by quote with the right owner. The second is
the gate metric (PRD 4, #89): deterministic, so its run-to-run spread is the
summarizer's alone. The LLM judge's match is reported next to it, not gated.

- recall = ground-truth items stated by at least one summary bullet / ground-truth items;
- precision = summary bullets that state at least one ground-truth item / summary bullets.

The aggregate sums the counts over every fixture before dividing (micro average),
so a fixture with more items weighs more. The judge (`evals.judge`) does the
matching; this module only counts, so it is pure and tested without an LLM.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from minutes.domain.script import MeetingScript
from minutes.domain.summary import Summary
from minutes.evals.ideal_transcript import ideal_files
from minutes.evals.judge import Judge, SummaryItem, action_item_ids
from minutes.evals.names import NamedLabel, NameScore, score_names
from minutes.evals.quote_match import GoldItem, match_by_quote, match_by_quote_and_owner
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
    owner_misses: tuple[str, ...]  # gold items found by quote, but never with their owner
    dropped: int  # items that failed the quote check (removed, or highlights kept unquoted)
    owned: KindResult  # matched by quote and owner: the gate metric


@dataclass(frozen=True, slots=True)
class FixtureResult:
    id: str
    action_items: KindResult
    summary: str
    judge_model: str | None
    quotes: QuoteResult | None = None  # None for a free-form summary
    names: NameScore | None = None  # None for a free-form summary
    named: tuple[NamedLabel, ...] = ()  # every remote label, its person and its name
    summary_model: str | None = None


def score_kind(items: tuple[SummaryItem, ...], gold: list[tuple[str, str]]) -> KindResult:
    """`gold` is (id, text) per ground-truth item."""
    stated = {m for item in items for m in item.matches}
    matched = [i for i in items if i.matches]
    return KindResult(
        Score(len(gold), len(items), len(matched), sum(gid in stated for gid, _ in gold)),
        missed=tuple(text for gid, text in gold if gid not in stated),
        extra=tuple(i.text for i in items if not i.matches),
    )


Transcript = Callable[[MeetingScript], tuple[str, str | None]]


def evaluate(
    script: MeetingScript,
    summarizer: Summarizer,
    judge: Judge,
    transcript: Transcript = ideal_files,
) -> FixtureResult:
    """Summarizes one fixture and scores it. `transcript` gives the
    (transcript.md, notes.md) the summarizer reads; by default the ideal ones."""
    transcript_md, summary = _summarize(script, summarizer, transcript)
    judgment = judge.judge(script, summary.markdown)
    judged = score_kind(judgment.action_items, _gold_texts(script))
    quotes, names, named = _code_scores(script, transcript_md, summary)
    return FixtureResult(
        script.id,
        judged,
        summary.markdown,
        judgment.judge_model,
        quotes,
        names,
        named,
        summary.model,
    )


def evaluate_quotes(
    script: MeetingScript, summarizer: Summarizer, transcript: Transcript = ideal_files
) -> QuoteResult | None:
    """One more summary of the fixture, scored in code only: the repeats of the
    gate, at one summary call each and no judge call. None for a free-form summary."""
    transcript_md, summary = _summarize(script, summarizer, transcript)
    return _code_scores(script, transcript_md, summary)[0]


def _summarize(
    script: MeetingScript, summarizer: Summarizer, transcript: Transcript
) -> tuple[str, Summary]:
    transcript_md, notes_md = transcript(script)
    # The attendee list the user would type in the app, so names can be checked against it.
    return transcript_md, summarizer.summarize(transcript_md, notes_md, attendees_of(script))


def _gold_texts(script: MeetingScript) -> list[tuple[str, str]]:
    """(id, "Owner: task") per ground-truth item, as the judge and the report show them."""
    names = {p.id: p.name for p in script.participants}
    return [
        (gid, f"{names.get(a.owner, a.owner)}: {a.task}")
        for gid, a in zip(action_item_ids(script), script.action_items, strict=True)
    ]


def _code_scores(
    script: MeetingScript, transcript_md: str, summary: Summary
) -> tuple[QuoteResult | None, NameScore | None, tuple[NamedLabel, ...]]:
    """The quote matches and speaker names of a structured summary."""
    if summary.structured is None:
        return None, None, ()
    structured = summary.structured
    _, _, turns = decode_transcript(transcript_md)
    speaker_names = name_speakers(remote_labels(turns), structured.speakers, attendees_of(script))
    names, named = score_names(script, turns, speaker_names)
    people = {p.id: p.name for p in script.participants}
    ids = action_item_ids(script)
    gold = [
        GoldItem(
            gid,
            a.quote,
            people.get(a.owner, a.owner),
            a.owner == script.you,
            tuple(people.values()),
        )
        for gid, a in zip(ids, script.action_items, strict=True)
    ]
    texts = _gold_texts(script)
    match = score_kind(
        match_by_quote(structured.action_items, [(g.id, g.quote) for g in gold]), texts
    )
    speakers = {p.label: p for p in structured.speakers}
    owned = score_kind(match_by_quote_and_owner(structured.action_items, gold, speakers), texts)
    missed_by_quote = set(match.missed)
    owner_misses = tuple(m for m in owned.missed if m not in missed_by_quote)
    return QuoteResult(match, owner_misses, len(summary.dropped), owned), names, named


def aggregate(results: list[FixtureResult]) -> Score:
    return sum((r.action_items.score for r in results), ZERO)


def aggregate_names(results: list[FixtureResult]) -> NameScore | None:
    """Names over every fixture, or None unless every summary was structured."""
    if not results or any(r.names is None for r in results):
        return None
    return sum((r.names for r in results if r.names is not None), NameScore(0, 0, 0))


def aggregate_quotes(results: list[FixtureResult], *, owned: bool = False) -> Score | None:
    """The quote match over every fixture (with owners when `owned`), or None unless
    every summary was structured."""
    return aggregate_quote_results([r.quotes for r in results], owned=owned)


def aggregate_quote_results(
    quotes: Sequence[QuoteResult | None], *, owned: bool = False
) -> Score | None:
    if not quotes or any(q is None for q in quotes):
        return None
    return sum(((q.owned if owned else q.match).score for q in quotes if q is not None), ZERO)


@dataclass(frozen=True, slots=True)
class Run:
    """One eval run: what the baseline file holds."""

    created_at: datetime
    transcripts: str  # "ideal", or the folder the transcripts were read from
    judge_model: str | None
    fixtures: tuple[FixtureResult, ...]  # the first repeat, scored by the judge too
    summary_model: str | None = None
    # The gate metric, by quote and owner over every fixture, once per repeat.
    quote_repeats: tuple[Score, ...] = ()
