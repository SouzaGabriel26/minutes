"""Summary eval: how many of a fixture's decisions and action items the summary
gets (recall), and how many of the summary's items are real (precision).

Per kind (decisions, action items):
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
from minutes.evals.judge import Judge, SummaryItem, action_item_ids, decision_ids
from minutes.ports.summarizer import Summarizer

KINDS = ("decisions", "action_items")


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
class FixtureResult:
    id: str
    decisions: KindResult
    action_items: KindResult
    summary: str
    judge_model: str | None

    def kind(self, name: str) -> KindResult:
        return self.decisions if name == "decisions" else self.action_items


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
    summary = summarizer.summarize(transcript_md, notes_md).markdown
    judgment = judge.judge(script, summary)
    names = {p.id: p.name for p in script.participants}
    decisions = list(zip(decision_ids(script), (d.text for d in script.decisions), strict=True))
    actions = list(
        zip(
            action_item_ids(script),
            (f"{names.get(a.owner, a.owner)}: {a.task}" for a in script.action_items),
            strict=True,
        )
    )
    return FixtureResult(
        script.id,
        score_kind(judgment.decisions, decisions),
        score_kind(judgment.action_items, actions),
        summary,
        judgment.judge_model,
    )


def aggregate(results: list[FixtureResult], kind: str) -> Score:
    return sum((r.kind(kind).score for r in results), ZERO)


@dataclass(frozen=True, slots=True)
class Run:
    """One eval run: what the baseline file holds."""

    created_at: datetime
    transcripts: str  # "ideal", or the folder the transcripts were read from
    judge_model: str | None
    fixtures: tuple[FixtureResult, ...]
