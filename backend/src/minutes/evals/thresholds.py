"""evals/thresholds.toml: what `minutes eval` gates on.

    [summary]
    sources = ["ideal", "headset"]   # transcripts the summary eval reads

    [[metric]]
    id = "transcription.all.wer"     # <eval>.<key>.<metric>
    max = 0.15                       # absolute floor (`min` when higher is better)
    tolerance = 0.01                 # optional: never closer to the baseline than this
    gate = true                      # false: reported, never fails the run

Every metric is checked two ways: against its absolute floor, and against the
committed baseline within a tolerance (the baseline's measured run-to-run spread,
the eval's own minimum, or `tolerance`, whichever is largest). The file lists
the report's rows in order; a metric it does not list is not in the table.
"""

import tomllib
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

# Where a metric comes from: the transcription eval, or the summary eval on one
# transcript source ("summary.ideal", "summary.headset", ...), search, or the chat's answers.
TRANSCRIPTION = "transcription"
SUMMARY = "summary"
RETRIEVAL = "retrieval"
ANSWERS = "answers"
IDEAL = "ideal"


@dataclass(frozen=True, slots=True)
class Threshold:
    id: str  # "<eval>.<key>.<metric>", e.g. "transcription.all.wer", "summary.headset.quote_recall"
    min: float | None = None  # fails below it
    max: float | None = None  # fails above it
    tolerance: float = 0.0  # the smallest change from the baseline that counts
    gate: bool = True

    @property
    def eval(self) -> str:
        return self.id.split(".")[0]

    @property
    def key(self) -> str:
        return self.id.split(".")[1]

    @property
    def metric(self) -> str:
        return self.id.split(".")[2]


@dataclass(frozen=True, slots=True)
class Thresholds:
    summary_sources: tuple[str, ...]  # "ideal" or a rendered variant
    metrics: tuple[Threshold, ...]


Rate = Annotated[float, Field(ge=0)]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _MetricToml(_Model):
    id: Annotated[
        str, Field(pattern=r"^(transcription|summary|retrieval|answers)\.[a-z0-9_-]+\.[a-z0-9_]+$")
    ]
    min: Rate | None = None
    max: Rate | None = None
    tolerance: Rate = 0.0
    gate: bool = True

    @model_validator(mode="after")
    def _one_floor(self) -> "_MetricToml":
        if self.min is not None and self.max is not None:
            raise ValueError(f"{self.id}: give min or max, not both")
        return self


class _SummaryToml(_Model):
    sources: list[str] = [IDEAL]


class _ThresholdsToml(_Model):
    summary: _SummaryToml = _SummaryToml()
    metric: list[_MetricToml]


def decode_thresholds(text: str) -> Thresholds:
    """Raises ValueError on malformed TOML, an unknown field or a duplicate id."""
    try:
        model = _ThresholdsToml.model_validate(tomllib.loads(text))
    except (tomllib.TOMLDecodeError, ValidationError) as e:
        raise ValueError(f"invalid thresholds: {e}") from e
    ids = [m.id for m in model.metric]
    if duplicates := sorted({i for i in ids if ids.count(i) > 1}):
        raise ValueError(f"invalid thresholds: listed twice: {', '.join(duplicates)}")
    summary_keys = {m.id.split(".")[1] for m in model.metric if m.id.startswith(f"{SUMMARY}.")}
    if unread := sorted(summary_keys - set(model.summary.sources)):
        # A summary metric on a source the run never summarizes could never be checked.
        raise ValueError(f"invalid thresholds: not in summary.sources: {', '.join(unread)}")
    return Thresholds(
        tuple(model.summary.sources),
        tuple(Threshold(m.id, m.min, m.max, m.tolerance, m.gate) for m in model.metric),
    )
