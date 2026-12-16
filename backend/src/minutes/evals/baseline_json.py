"""evals/baselines/summary.json: the summary eval's committed numbers.

Written by `minutes eval summary` after every complete run and committed, so
git history keeps every baseline and the next run can show what changed.
Precision and recall are stored next to the counts they come from, rounded,
for people reading the file; decoding recomputes them from the counts.

Schema 2 scores action items only (schema 1 also scored a Decisions section the
summary no longer has); a schema 1 file is reported as unreadable, so the first
run after the change shows no deltas. A structured summary adds an optional
`quotes` per fixture and `quote_match` in the aggregate, and from Phase 3 `names`
in both; files without them still read, so later runs compare with the Phase 1
baselines. From PRD 4 (#89) a structured summary also adds `owned` per fixture and
`quote_owned` in the aggregate (the match by quote and owner), and the file keeps
`summary_model` and `quote_repeats`: the aggregate match by quote and owner of each
repeat, which the gate compares with (`summary_gate`).
"""

import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from minutes.evals.names import NameScore
from minutes.evals.summary import (
    FixtureResult,
    KindResult,
    QuoteResult,
    Run,
    Score,
    aggregate,
    aggregate_names,
    aggregate_quotes,
)
from minutes.formats.timestamps import format_iso

SCHEMA_VERSION = 2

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


class QuotesJson(_Model):
    match: KindJson
    owner_misses: list[str]
    dropped: Count
    owned: KindJson | None = None  # PRD 4; older files have none


class NameScoreJson(_Model):
    accuracy: float | None
    precision: float | None
    labels: Count
    shown: Count
    right: Count


class NamedLabelJson(_Model):
    label: str
    person: str | None
    name: str | None
    score: float | None
    shown: bool
    right: bool


class NamesJson(NameScoreJson):
    labels_named: list[NamedLabelJson]


class FixtureJson(_Model):
    id: str
    action_items: KindJson
    # Only for a structured summary (Phase 2); older files have none.
    quotes: QuotesJson | None = None
    # Speaker names (Phase 3); older files have none.
    names: NamesJson | None = None


class AggregateJson(_Model):
    action_items: ScoreJson
    quote_match: ScoreJson | None = None
    quote_owned: ScoreJson | None = None
    names: NameScoreJson | None = None


class BaselineJson(_Model):
    schema_version: int
    created_at: str
    transcripts: str
    judge_model: str | None
    aggregate: AggregateJson
    fixtures: list[FixtureJson]
    summary_model: str | None = None
    quote_repeats: list[ScoreJson] | None = None  # PRD 4; older files have none


# What a previous run is read back as: action item counts per fixture id.
Scores = dict[str, Score]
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
    quotes = aggregate_quotes(results)
    owned = aggregate_quotes(results, owned=True)
    names = aggregate_names(results)
    model = BaselineJson(
        schema_version=SCHEMA_VERSION,
        created_at=format_iso(run.created_at),
        transcripts=run.transcripts,
        judge_model=run.judge_model,
        aggregate=AggregateJson(
            action_items=ScoreJson(**_score_fields(aggregate(results))),
            quote_match=None if quotes is None else ScoreJson(**_score_fields(quotes)),
            quote_owned=None if owned is None else ScoreJson(**_score_fields(owned)),
            names=None if names is None else NameScoreJson(**_name_fields(names)),
        ),
        fixtures=[
            FixtureJson(
                id=r.id,
                action_items=_kind(r.action_items),
                quotes=_quotes(r.quotes),
                names=_names(r),
            )
            for r in results
        ],
        summary_model=run.summary_model,
        quote_repeats=[ScoreJson(**_score_fields(s)) for s in run.quote_repeats] or None,
    )
    return model.model_dump_json(indent=2) + "\n"


def _name_fields(score: NameScore) -> dict[str, object]:
    def rounded(value: float | None) -> float | None:
        return None if value is None else round(value, 3)

    return {
        "accuracy": rounded(score.accuracy),
        "precision": rounded(score.precision),
        "labels": score.labels,
        "shown": score.shown,
        "right": score.right,
    }


def _names(result: FixtureResult) -> NamesJson | None:
    if result.names is None:
        return None
    return NamesJson(
        **_name_fields(result.names),
        labels_named=[
            NamedLabelJson(
                label=n.label,
                person=n.person,
                name=n.name,
                score=n.score,
                shown=n.shown,
                right=n.right,
            )
            for n in result.named
        ],
    )


def _quotes(result: QuoteResult | None) -> QuotesJson | None:
    if result is None:
        return None
    return QuotesJson(
        match=_kind(result.match),
        owner_misses=list(result.owner_misses),
        dropped=result.dropped,
        owned=_kind(result.owned),
    )


def _score(j: ScoreJson) -> Score:
    return Score(j.gold, j.items, j.matched_items, j.found)


def decode_scores(text: str) -> Scores:
    """Each fixture's counts under its id, and the aggregate under `AGGREGATE`.
    Raises ValueError on a malformed file."""
    model = _decode(text)
    scores: Scores = {AGGREGATE: _score(model.aggregate.action_items)}
    for f in model.fixtures:
        scores[f.id] = _score(f.action_items)
    return scores


def decode_quote_repeats(text: str) -> tuple[Score, ...]:
    """The gate's reference: the match by quote and owner of each repeat, empty for a
    file saved before the gate. Raises ValueError on a malformed file."""
    return tuple(_score(s) for s in _decode(text).quote_repeats or ())


def _decode(text: str) -> BaselineJson:
    try:
        version = json.loads(text).get("schema_version")
    except (json.JSONDecodeError, AttributeError) as e:
        raise ValueError(f"not a baseline file: {e}") from e
    # Checked before the schema, so an older file says why it cannot be read.
    if version != SCHEMA_VERSION:
        raise ValueError(f"unsupported schema_version {version}")
    return BaselineJson.model_validate_json(text)


def decode_aggregate(text: str) -> tuple[Score, NameScore | None, frozenset[str]]:
    """The aggregate's judged action items and speaker names, and the fixture ids
    they add up (`minutes eval`'s baseline; the quote match is read per repeat,
    `decode_quote_repeats`). Raises ValueError on a malformed file."""
    model = _decode(text)
    a = model.aggregate
    names = None if a.names is None else NameScore(a.names.labels, a.names.shown, a.names.right)
    return _score(a.action_items), names, frozenset(f.id for f in model.fixtures)
