"""evals/baselines/retrieval.json: the retrieval eval's committed numbers.

The place of every fact is stored, so a later run can say which ones moved. The
scores are there for people reading the file; decoding computes them again.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.search import SearchMode
from minutes.evals.retrieval import CUTOFFS, FactResult, QuestionResult, score
from minutes.formats.timestamps import format_iso

SCHEMA_VERSION = 1

Positive = Annotated[int, Field(ge=1)]


@dataclass(frozen=True, slots=True)
class RetrievalSetup:
    """What the eval compares."""

    model: str  # a key of EMBEDDING_MODELS
    chunk_tokens: int
    mode: SearchMode
    contexts: bool = True  # with the LLM's sentence about each chunk

    def __str__(self) -> str:
        return f"{self.model}, chunks of {self.chunk_tokens} tokens, {self.mode.value}" + (
            "" if self.contexts else ", no contexts"
        )


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class SetupJson(_Model):
    model: str
    chunk_tokens: Positive
    mode: str
    contexts: bool = False  # baselines from before the contexts have no key


class ScoreJson(_Model):
    facts: Positive
    recall: dict[str, float]  # by cutoff
    budget_recall: float
    mrr: float


class FactJson(_Model):
    rank: Positive | None
    tokens: Positive | None


class QuestionJson(_Model):
    id: str
    kind: str
    language: str
    facts: list[FactJson]


class RetrievalJson(_Model):
    schema_version: Literal[1]
    created_at: str
    setup: SetupJson
    score: ScoreJson
    questions: list[QuestionJson]


def encode_retrieval(
    setup: RetrievalSetup, results: tuple[QuestionResult, ...], created_at: datetime
) -> str:
    total = score(results)
    model = RetrievalJson(
        schema_version=SCHEMA_VERSION,
        created_at=format_iso(created_at),
        setup=SetupJson(
            model=setup.model,
            chunk_tokens=setup.chunk_tokens,
            mode=setup.mode.value,
            contexts=setup.contexts,
        ),
        score=ScoreJson(
            facts=total.facts,
            recall={str(k): round(v, 3) for k, v in zip(CUTOFFS, total.recall, strict=True)},
            budget_recall=round(total.budget_recall, 3),
            mrr=round(total.mrr, 3),
        ),
        questions=[
            QuestionJson(
                id=r.id,
                kind=r.kind,
                language=r.language,
                facts=[FactJson(rank=f.rank, tokens=f.tokens) for f in r.facts],
            )
            for r in results
        ],
    )
    return model.model_dump_json(indent=2) + "\n"


def decode_retrieval(text: str) -> tuple[RetrievalSetup, tuple[QuestionResult, ...]]:
    """Raises ValueError on a malformed file."""
    model = RetrievalJson.model_validate_json(text)
    setup = RetrievalSetup(
        model.setup.model,
        model.setup.chunk_tokens,
        SearchMode(model.setup.mode),
        model.setup.contexts,
    )
    return setup, tuple(
        QuestionResult(
            q.id, q.kind, q.language, tuple(FactResult(f.rank, f.tokens) for f in q.facts)
        )
        for q in model.questions
    )
