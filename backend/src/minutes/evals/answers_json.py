"""The answer eval's files: `evals/baselines/answers.json`, the committed run, and the
progress of a run that has not ended, one answer per line.

Every answer is kept with its text, which is about synthetic meetings only, so a wrong
one can be read later. The scores are there for people; decoding computes them again.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.chat import Outcome
from minutes.domain.library import Library, Question
from minutes.evals.answers import AnswerScore, Cited, Graded, Reply, Row, Usage, Verdict, score
from minutes.formats.timestamps import format_iso

SCHEMA_VERSION = 1


@dataclass(frozen=True, slots=True)
class AnswersRun:
    rows: tuple[Row, ...]
    chat_model: str | None
    judge_model: str | None

    def rounds(self, whole: bool = False) -> list[list[Graded]]:
        """The answers of each round, in the dataset's order."""
        numbers = sorted({r.round for r in self.rows if r.whole == whole})
        return [[r.graded for r in self.rows if (r.round, r.whole) == (n, whole)] for n in numbers]

    @property
    def scores(self) -> list[AnswerScore]:
        return [score(graded) for graded in self.rounds()]

    @property
    def questions(self) -> frozenset[str]:
        return frozenset(r.graded.question.id for r in self.rows)


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class CitedJson(_Model):
    meeting: str
    start_ms: int | None
    proves: bool


class VerdictJson(_Model):
    stated: list[int]  # the facts' places, from 1
    contradictions: list[str]


class RowJson(_Model):
    round: Annotated[int, Field(ge=1)]
    whole: bool
    question: str
    right: bool
    outcome: Annotated[Outcome | None, Field(strict=False)]
    error: str | None
    text: str
    sources: list[CitedJson]
    invented: int
    tools: list[str]
    calls: int
    tokens: int
    judge_tokens: int
    seconds: float
    first_words_seconds: float | None
    verdict: VerdictJson | None


class AnswersJson(_Model):
    schema_version: Literal[1]
    created_at: str
    chat_model: str | None
    judge_model: str | None
    scores: list[dict[str, float | None]]  # one per round
    answers: list[RowJson]


class ProgressJson(_Model):
    """The first line of a progress file: what its answers were made with."""

    made_with: str


def encode_answers(run: AnswersRun, created_at: datetime) -> str:
    model = AnswersJson(
        schema_version=SCHEMA_VERSION,
        created_at=format_iso(created_at),
        chat_model=run.chat_model,
        judge_model=run.judge_model,
        scores=[
            {k: None if v is None else round(v, 3) for k, v in s.metrics().items()}
            for s in run.scores
        ],
        answers=[_row_json(r) for r in run.rows],
    )
    return model.model_dump_json(indent=2) + "\n"


def decode_answers(text: str, library: Library) -> AnswersRun:
    """Raises ValueError on a malformed file, or one about questions that have changed."""
    model = AnswersJson.model_validate_json(text)
    questions = {q.id: q for q in library.questions}
    rows = tuple(_row(r, questions) for r in model.answers)
    return AnswersRun(rows, model.chat_model, model.judge_model)


def encode_progress(made_with: str) -> str:
    return ProgressJson(made_with=made_with).model_dump_json() + "\n"


def encode_row(row: Row) -> str:
    return _row_json(row).model_dump_json() + "\n"


def decode_progress(text: str, made_with: str, library: Library) -> list[Row]:
    """The answers so far; none when they were made with something else. The last line can
    be cut, by a kill in the middle of it."""
    lines = text.split("\n")
    try:
        if ProgressJson.model_validate_json(lines[0]).made_with != made_with:
            return []
    except ValueError:
        return []
    questions = {q.id: q for q in library.questions}
    rows = []
    for line in lines[1:]:
        try:
            json.loads(line)
        except ValueError:
            continue
        rows.append(_row(RowJson.model_validate_json(line), questions))
    return rows


def _row_json(row: Row) -> RowJson:
    reply, verdict = row.graded.reply, row.graded.verdict
    return RowJson(
        round=row.round,
        whole=row.whole,
        question=row.graded.question.id,
        right=row.graded.right,
        outcome=reply.outcome,
        error=reply.error,
        text=reply.text,
        sources=[
            CitedJson(meeting=s.meeting, start_ms=s.start_ms, proves=s.proves)
            for s in reply.sources
        ],
        invented=reply.invented,
        tools=list(reply.tools),
        calls=reply.usage.calls,
        tokens=reply.usage.tokens,
        judge_tokens=row.judge_tokens,
        seconds=round(reply.usage.seconds, 1),
        first_words_seconds=(
            None if reply.usage.first_words_s is None else round(reply.usage.first_words_s, 1)
        ),
        verdict=None
        if verdict is None
        else VerdictJson(
            stated=[i + 1 for i in verdict.stated], contradictions=list(verdict.contradictions)
        ),
    )


def _row(r: RowJson, questions: Mapping[str, Question]) -> Row:
    question = questions.get(r.question)
    if question is None:
        raise ValueError(f"there is no question {r.question!r} in the dataset")
    stated: Sequence[int] = [] if r.verdict is None else r.verdict.stated
    if any(not 1 <= n <= len(question.facts) for n in stated):
        raise ValueError(f"the facts of {r.question!r} have changed")
    reply = Reply(
        r.outcome,
        r.text,
        tuple(Cited(s.meeting, s.start_ms, s.proves) for s in r.sources),
        r.invented,
        tuple(r.tools),
        Usage(r.calls, r.tokens, r.seconds, r.first_words_seconds),
        r.error,
    )
    verdict = (
        None
        if r.verdict is None
        else Verdict(tuple(n - 1 for n in stated), tuple(r.verdict.contradictions))
    )
    return Row(r.round, r.whole, Graded(question, reply, verdict), r.judge_tokens)
