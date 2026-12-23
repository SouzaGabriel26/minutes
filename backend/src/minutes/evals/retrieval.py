"""Scores search against the question dataset (`fixtures/library/`), with no LLM call.

The unit is a fact, one thing a right answer has to say. A fact is found at the
place of the first chunk that holds any of its passages. Questions with no facts
(counts, off-topic, unanswerable) are not about search and are left out.
"""

import statistics
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from minutes.domain.chunk import MeetingChunk
from minutes.domain.library import Library, Passage, Question
from minutes.domain.search import SearchFilter, SearchHit
from minutes.rag.chunking import CHARS_PER_TOKEN
from minutes.text import normalize

# How many chunks are looked at. A fact further down counts as not found.
DEPTH = 50
# The places recall is reported at: the agent reads 8 per search (`rag/tools.py`), and
# `minutes search` shows 10.
CUTOFFS = (5, 8, 10)
# Recall within this much text too: ten chunks of 600 tokens hold more than ten of 150,
# but the agent also pays to read them.
TOKEN_BUDGET = 1000

# The question and where it may look, best chunk first.
Search = Callable[[str, SearchFilter, int], Sequence[SearchHit]]


@dataclass(frozen=True, slots=True)
class FactResult:
    rank: int | None  # from 1; None: not in the first DEPTH chunks
    tokens: int | None  # text read down to that chunk, included (estimated)

    def __post_init__(self) -> None:
        if (self.rank is None) != (self.tokens is None):
            raise ValueError("rank and tokens are set together")


@dataclass(frozen=True, slots=True)
class QuestionResult:
    id: str
    kind: str
    language: str
    facts: tuple[FactResult, ...]  # in the question's order


@dataclass(frozen=True, slots=True)
class RetrievalScore:
    facts: int
    recall: tuple[float, ...]  # one per CUTOFFS
    budget_recall: float  # found within TOKEN_BUDGET
    mrr: float  # mean of 1 / rank, 0 for a fact not found


def evaluate_retrieval(library: Library, search: Search) -> tuple[QuestionResult, ...]:
    """One result per question that has facts. A question asked inside a meeting only
    searches there; no other filter is set, since choosing them is the agent's job."""
    return tuple(_evaluate(q, search) for q in library.questions if q.facts)


def _evaluate(question: Question, search: Search) -> QuestionResult:
    where = SearchFilter(meetings=frozenset({question.scope}) if question.scope else None)
    chunks = [hit.chunk for hit in search(question.text, where, DEPTH)]
    return QuestionResult(
        id=question.id,
        kind=question.kind.value,
        language=question.language,
        facts=tuple(_find(fact.passages, chunks) for fact in question.facts),
    )


def _find(passages: Sequence[Passage], chunks: Iterable[MeetingChunk]) -> FactResult:
    chars = 0
    for rank, chunk in enumerate(chunks, 1):
        chars += len(chunk.text)
        if any(holds(chunk, p) for p in passages):
            return FactResult(rank, -(-chars // CHARS_PER_TOKEN))
    return FactResult(None, None)


def holds(chunk: MeetingChunk, passage: Passage) -> bool:
    """Whether the chunk has the passage's words, from the same source and moment. A
    quote cut in two by the chunking is in neither piece: see `unreachable`."""
    if chunk.meeting_id != passage.meeting or chunk.kind.value != passage.source:
        return False
    if chunk.start_ms is None or chunk.end_ms is None:
        return False
    if not chunk.start_ms <= passage.at_ms <= chunk.end_ms:
        return False
    return f" {normalize(passage.quote)} " in f" {normalize(chunk.text)} "


def unreachable(library: Library, chunks: Sequence[MeetingChunk]) -> list[str]:
    """The facts no chunk holds, which no search could find: a fault of the chunking or
    of the index, not of the ranking."""
    return [
        f"{q.id}: {fact.text}"
        for q in library.questions
        for fact in q.facts
        if not any(holds(c, p) for c in chunks for p in fact.passages)
    ]


def score(results: Iterable[QuestionResult]) -> RetrievalScore:
    """Every fact weighs the same. Raises ValueError when there is none."""
    facts = [f for r in results for f in r.facts]
    if not facts:
        raise ValueError("no facts to score")
    return RetrievalScore(
        facts=len(facts),
        recall=tuple(
            statistics.fmean(f.rank is not None and f.rank <= k for f in facts) for k in CUTOFFS
        ),
        budget_recall=statistics.fmean(
            f.tokens is not None and f.tokens <= TOKEN_BUDGET for f in facts
        ),
        mrr=statistics.fmean(0.0 if f.rank is None else 1 / f.rank for f in facts),
    )


def groups(results: Sequence[QuestionResult]) -> dict[str, list[QuestionResult]]:
    """All the questions, then by kind and by language, in the dataset's order."""
    found = {"all": list(results)}
    for r in results:
        found.setdefault(r.kind, []).append(r)
    for r in results:
        found.setdefault(r.language, []).append(r)
    return found


def moved(
    now: Sequence[QuestionResult], before: Sequence[QuestionResult], k: int
) -> tuple[list[str], list[str]]:
    """(gained, lost): the facts that entered or left the first `k` places, as
    `<question> #<fact>`. Questions only one side has, or whose facts changed, are left out."""
    old = {r.id: r.facts for r in before}
    gained: list[str] = []
    lost: list[str] = []
    for r in now:
        facts = old.get(r.id, ())
        if len(facts) != len(r.facts):
            continue
        for i, (new, was) in enumerate(zip(r.facts, facts, strict=True), 1):
            is_in, was_in = (f.rank is not None and f.rank <= k for f in (new, was))
            if is_in != was_in:
                (gained if is_in else lost).append(f"{r.id} #{i}")
    return gained, lost
