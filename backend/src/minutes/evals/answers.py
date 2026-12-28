"""Scores the chat's answers to the question dataset (`fixtures/library/`).

What code can check is checked in code: counts and lists of meetings, refusals, "not
found" and citations. Only whether an answer says the expected facts needs an LLM
(`answer_judge.py`). An answer the app would show as another kind of answer is wrong
whatever it says: the facts under a "not found" come with a button to look elsewhere.

Two places for the numbers of one question: `Reply` is what the chat did, `Graded` is what
it was worth. Pure: the replies are made by `answers_run.py`,
which loads LangGraph and so is imported only by a run.
"""

import re
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from minutes.domain.chat import Outcome, Source
from minutes.domain.chunk import MeetingChunk
from minutes.domain.library import LISTING, Passage, Question, QuestionKind
from minutes.evals.retrieval import holds


class OverBudget(RuntimeError):
    """A run reached the tokens it was allowed."""


@dataclass(frozen=True, slots=True)
class Cited:
    """A source the answer shows."""

    meeting: str
    start_ms: int | None
    proves: bool  # opening it shows one of the expected facts


@dataclass(frozen=True, slots=True)
class Usage:
    calls: int  # LLM calls
    tokens: int  # in and out, cached ones included
    seconds: float
    first_words_s: float | None  # None: no words came


@dataclass(frozen=True, slots=True)
class Reply:
    """What the chat did with a question. `outcome` None: it ended with `error`."""

    outcome: Outcome | None
    text: str
    sources: tuple[Cited, ...]
    invented: int  # citations of a number no tool gave, which the chat took out
    tools: tuple[str, ...]  # the calls, in order
    usage: Usage
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Verdict:
    """The judge's: which of the question's facts the answer says, by place from 0, and
    what it says against the expected answer."""

    stated: tuple[int, ...]
    contradictions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Graded:
    question: Question
    reply: Reply
    verdict: Verdict | None = None  # only for a question with facts

    def __post_init__(self) -> None:
        if (self.verdict is not None) != needs_judge(self.question, self.reply):
            raise ValueError(f"{self.question.id}: a verdict goes with an answer about facts")

    @property
    def right(self) -> bool:
        q, reply = self.question, self.reply
        match q.kind:
            case QuestionKind.OFF_TOPIC:
                return reply.outcome is Outcome.REFUSED
            case QuestionKind.NOT_FOUND:
                return reply.outcome is Outcome.NOT_FOUND
            case QuestionKind.NO_SUMMARY:
                # The app offers Summarize for the meeting such an answer cites.
                cited = {s.meeting for s in reply.sources}
                return reply.outcome is Outcome.NOT_FOUND and set(q.meetings) <= cited
            case kind if kind in LISTING:
                return reply.outcome is Outcome.ANSWERED and lists_exactly(q, reply)
            case _:
                v = self.verdict
                return v is not None and not v.contradictions and len(v.stated) == len(q.facts)

    @property
    def proven(self) -> bool:
        return any(s.proves for s in self.reply.sources)


@dataclass(frozen=True, slots=True)
class Row:
    """One question answered once."""

    round: int  # from 1
    whole: bool  # with the whole meeting in the prompt, not by the chat
    graded: Graded
    judge_tokens: int

    @property
    def key(self) -> tuple[int, bool, str]:
        return self.round, self.whole, self.graded.question.id

    @property
    def tokens(self) -> int:
        return self.graded.reply.usage.tokens + self.judge_tokens


def compared(question: Question) -> bool:
    """Asked inside one meeting that can be read: what the comparison is about."""
    return question.scope is not None and question.kind is not QuestionKind.NO_SUMMARY


def needs_judge(question: Question, reply: Reply) -> bool:
    return bool(question.facts) and reply.outcome is Outcome.ANSWERED


def cite(source: Source, question: Question) -> Cited:
    passages = [p for f in question.facts for p in f.passages]
    if question.kind is QuestionKind.TASK:
        # Text written from a meeting, such as an email, is told to cite only the meeting.
        proves = any(source.meeting_id == p.meeting for p in passages)
    else:
        proves = any(_holds(source, p) for p in passages)
    return Cited(source.meeting_id, source.start_ms, proves)


def _holds(source: Source, passage: Passage) -> bool:
    if source.kind is None or source.start_ms is None or source.end_ms is None:
        return False  # a whole meeting shows no moment
    return holds(
        MeetingChunk(
            source.kind,
            source.text,
            source.meeting_id,
            source.title,
            source.started_at,
            (),
            source.start_ms,
            source.end_ms,
        ),
        passage,
    )


# --- counts ---

_WORDS = {
    word: n
    for n, words in enumerate(
        (
            "zero nenhuma none",
            "uma one",
            "duas two",
            "três three",
            "quatro four",
            "cinco five",
            "seis six",
            "sete seven",
            "oito eight",
            "nove nine",
            "dez ten",
            "onze eleven",
            "doze twelve",
            "treze thirteen",
            "quatorze catorze fourteen",
            "quinze fifteen",
            "dezesseis sixteen",
            "dezessete seventeen",
            "dezoito eighteen",
            "dezenove nineteen",
            "vinte twenty",
        )
    )
    for word in words.split()
}
# Whole names, so that "4 outras" and "12 marketing calls" keep their numbers.
_MONTH = (
    r"(?:jan(?:eiro|uary)?|fev(?:ereiro)?|feb(?:ruary)?|mar(?:ço|ch)?|abr(?:il)?|apr(?:il)?|maio?"
    r"|may|jun(?:ho|e)?|jul(?:ho|y)?|ago(?:sto)?|aug(?:ust)?|set(?:embro)?|sep(?:t(?:ember)?)?"
    r"|out(?:ubro)?|oct(?:ober)?|nov(?:embro|ember)?|dez(?:embro)?|dec(?:ember)?)\b"
)
_DAYS = r"\d{1,2}(?:st|nd|rd|th|º)?(?:\s*(?:a|e|to|and|-|–|até)\s*\d{1,2}(?:st|nd|rd|th)?)?"
# What has a number and is not a count: citations, times, dates and years.
_NOT_COUNTS = re.compile(
    r"\[[^\]]*\]|\d{1,2}:\d{2}(?::\d{2})?|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?"
    rf"|\b{_DAYS}\s+(?:de\s+)?{_MONTH}|\b{_MONTH}\s+{_DAYS}(?!\d)|\b(?:19|20)\d{{2}}\b",
    re.I,
)
_COUNT = re.compile(rf"\b(?:\d+|{'|'.join(_WORDS)})\b", re.I)


def stated_count(text: str) -> int | None:
    """The first count an answer gives, as a number or a word."""
    found = _COUNT.search(_NOT_COUNTS.sub(" ", text))
    if found is None:
        return None
    word = found[0].lower()
    return int(word) if word.isdigit() else _WORDS[word]


def lists_exactly(question: Question, reply: Reply) -> bool:
    """The right total for "how many". For "which", every right meeting cited, and no other
    unless the total says it is not one of them: an answer may cite a meeting to explain why
    it does not count."""
    cited, expected = {s.meeting for s in reply.sources}, set(question.meetings)
    right_total = stated_count(reply.text) == len(expected)
    if question.kind is QuestionKind.COUNT and stated_count(reply.text) is not None:
        return right_total
    return cited == expected or (right_total and expected < cited)


# --- the scores ---


@dataclass(frozen=True, slots=True)
class AnswerScore:
    """Shares from 0 to 1; None when the round has no such question. A round is every
    question asked once."""

    correct: float | None  # answers with every expected fact and nothing against them
    facts: float | None  # expected facts said, over all of those questions
    counts: float | None  # counts and lists of meetings that are exact
    refusals: float | None  # off-topic questions refused
    not_found: float | None  # questions the meetings cannot answer, and said so
    citations: float | None  # citations written that point at something a tool gave
    evidence: float | None  # answers about facts with a citation that proves one
    searches: float  # tool calls per question; this and what follows are means or medians
    first_words_s: float | None
    seconds: float
    tokens: float

    def metrics(self) -> dict[str, float | None]:
        return {
            "correct": self.correct,
            "facts": self.facts,
            "counts": self.counts,
            "refusals": self.refusals,
            "not_found": self.not_found,
            "citations": self.citations,
            "evidence": self.evidence,
            "searches": self.searches,
            "first_words_seconds": self.first_words_s,
            "seconds": self.seconds,
            "tokens": self.tokens,
        }


# Lower is better only for what an answer costs.
COSTS = frozenset({"searches", "first_words_seconds", "seconds", "tokens"})


def score(graded: Sequence[Graded]) -> AnswerScore:
    """Raises ValueError when there is nothing to score."""
    if not graded:
        raise ValueError("no answers to score")
    about_facts = [g for g in graded if g.question.facts]
    facts = sum(len(g.question.facts) for g in about_facts)
    said = sum(len(g.verdict.stated) for g in about_facts if g.verdict is not None)
    shown = sum(len(g.reply.sources) for g in graded)
    invented = sum(g.reply.invented for g in graded)
    begun = [g.reply.usage.first_words_s for g in graded if g.reply.usage.first_words_s is not None]

    def right(*kinds: QuestionKind) -> float | None:
        return _share(g.right for g in graded if g.question.kind in kinds)

    return AnswerScore(
        correct=_share(g.right for g in about_facts),
        facts=said / facts if facts else None,
        counts=right(*LISTING),
        refusals=right(QuestionKind.OFF_TOPIC),
        not_found=right(QuestionKind.NOT_FOUND, QuestionKind.NO_SUMMARY),
        citations=shown / (shown + invented) if shown + invented else None,
        evidence=_share(g.proven for g in about_facts),
        searches=statistics.fmean(len(g.reply.tools) for g in graded),
        first_words_s=statistics.median(begun) if begun else None,
        seconds=statistics.median(g.reply.usage.seconds for g in graded),
        tokens=statistics.median(g.reply.usage.tokens for g in graded),
    )


def _share(values: Iterable[bool]) -> float | None:
    found = list(values)
    return statistics.fmean(found) if found else None


def problem(graded: Graded) -> str | None:
    """Why the answer is wrong, for the report; None when it is right."""
    if graded.right:
        return None
    q, reply, verdict = graded.question, graded.reply, graded.verdict
    if reply.outcome is None:
        return f"no answer: {reply.error}"
    if verdict is not None:
        missing = [f.text for i, f in enumerate(q.facts) if i not in verdict.stated]
        parts = [f"does not say: {m}" for m in missing]
        return "; ".join([*parts, *(f"contradicts: {c}" for c in verdict.contradictions)])
    if q.kind in LISTING and reply.outcome is Outcome.ANSWERED:
        cited = ", ".join(sorted({s.meeting for s in reply.sources})) or "none"
        return (
            f"expected {len(q.meetings)} ({', '.join(q.meetings)}), "
            f"said {stated_count(reply.text)}, cited {cited}"
        )
    if q.kind is QuestionKind.NO_SUMMARY and reply.outcome is Outcome.NOT_FOUND:
        return f"does not cite {', '.join(q.meetings)}, so the app cannot offer to summarize it"
    return f"ended as {reply.outcome.value}"
