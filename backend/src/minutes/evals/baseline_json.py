"""evals/baselines/summary.json: the summary eval's committed numbers.

Written by `minutes eval summary` after every complete run and committed, so
git history keeps every baseline and the next run can show what changed.
Precision and recall are stored next to the counts they come from, rounded,
for people reading the file; decoding recomputes them from the counts.
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from minutes.evals.summary import KINDS, KindResult, Run, Score, aggregate
from minutes.formats.timestamps import format_iso

SCHEMA_VERSION = 1

Count = Annotated[int, Field(ge=0)]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class ScoreJson(_Model):
    precision: float | None
    recall: float | None
    gold: Count
    items: Count
    matched_items: Count
    found: Count


class KindJson(ScoreJson):
    missed: list[str]
    extra: list[str]


class FixtureJson(_Model):
    id: str
    decisions: KindJson
    action_items: KindJson


class AggregateJson(_Model):
    decisions: ScoreJson
    action_items: ScoreJson


class BaselineJson(_Model):
    schema_version: int
    created_at: str
    transcripts: str
    judge_model: str | None
    aggregate: AggregateJson
    fixtures: list[FixtureJson]


# What a previous run is read back as: counts per fixture id and per kind.
Scores = dict[str, dict[str, Score]]
AGGREGATE = "all fixtures"  # not a valid fixture id (ids are slugs)


def _score_fields(score: Score) -> dict[str, object]:
    def rounded(value: float | None) -> float | None:
        return None if value is None else round(value, 3)

    return {
        "precision": rounded(score.precision),
        "recall": rounded(score.recall),
        "gold": score.gold,
        "items": score.items,
        "matched_items": score.matched_items,
        "found": score.found,
    }


def _kind(result: KindResult) -> KindJson:
    return KindJson(
        **_score_fields(result.score), missed=list(result.missed), extra=list(result.extra)
    )


def encode_run(run: Run) -> str:
    results = list(run.fixtures)
    model = BaselineJson(
        schema_version=SCHEMA_VERSION,
        created_at=format_iso(run.created_at),
        transcripts=run.transcripts,
        judge_model=run.judge_model,
        aggregate=AggregateJson(
            **{k: ScoreJson(**_score_fields(aggregate(results, k))) for k in KINDS}
        ),
        fixtures=[
            FixtureJson(id=r.id, decisions=_kind(r.decisions), action_items=_kind(r.action_items))
            for r in results
        ],
    )
    return model.model_dump_json(indent=2) + "\n"


def _score(j: ScoreJson) -> Score:
    return Score(j.gold, j.items, j.matched_items, j.found)


def decode_scores(text: str) -> Scores:
    """Each fixture's counts under its id, and the aggregate under `AGGREGATE`.
    Raises ValueError on a malformed file."""
    model = BaselineJson.model_validate_json(text)
    if model.schema_version != SCHEMA_VERSION:
        raise ValueError(f"unsupported schema_version {model.schema_version}")
    scores: Scores = {AGGREGATE: {k: _score(getattr(model.aggregate, k)) for k in KINDS}}
    for f in model.fixtures:
        scores[f.id] = {k: _score(getattr(f, k)) for k in KINDS}
    return scores
