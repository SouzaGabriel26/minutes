"""`minutes eval`'s gate: each metric of `evals/thresholds.toml` measured, compared
with its baseline and its absolute floor, and given a status.

A metric fails when it is past its floor, or worse than the baseline by more
than the tolerance. The tolerance is the largest of the baseline's measured
run-to-run spread (the transcription eval's `tolerance`), the metric's
`tolerance` in the toml, and zero. Pure: the measurements are made by the evals.
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from minutes.domain.evaluation import EvalReport
from minutes.domain.library import LISTING, QuestionKind
from minutes.evals import summary_gate
from minutes.evals.answers import COSTS, Graded
from minutes.evals.answers_json import AnswersRun
from minutes.evals.names import NameScore
from minutes.evals.retrieval import CUTOFFS, QuestionResult
from minutes.evals.retrieval import score as retrieval_score
from minutes.evals.summary import Score
from minutes.evals.thresholds import ANSWERS, RETRIEVAL, SUMMARY, TRANSCRIPTION, Threshold
from minutes.evals.transcription import HIGHER_IS_BETTER, compare

# pass: within floor and tolerance; better: beyond tolerance, in the good direction;
# fail: past the floor or worse beyond tolerance; report: not gated (see `note`);
# skipped: not measured in this run (e.g. a summary source that was not run).
Status = Literal["pass", "better", "fail", "report", "skipped"]

# Time depends on the machine; a baseline from another machine is not compared.
TIME_METRICS = ("seconds", "realtime_factor")
# Not rates, so not shown as percentages.
PLAIN_METRICS = frozenset({*TIME_METRICS, *COSTS, "mrr"})


@dataclass(frozen=True, slots=True)
class Measurement:
    current: float | None  # None: the eval could not compute it (e.g. no items to score)
    baseline: float | None  # None: no baseline, or not comparable (another machine)
    tolerance: float  # measured from the baseline's runs; 0 when it has one run
    higher_is_better: bool


@dataclass(frozen=True, slots=True)
class Row:
    threshold: Threshold
    measurement: Measurement | None  # None when skipped
    tolerance: float  # the one applied
    status: Status
    note: str  # why it failed or is only reported; empty when it passed

    @property
    def delta(self) -> float | None:
        m = self.measurement
        if m is None or m.current is None or m.baseline is None:
            return None
        return m.current - m.baseline


def check(threshold: Threshold, measurement: Measurement | None) -> Row:
    tolerance = max(threshold.tolerance, measurement.tolerance if measurement else 0.0)
    if measurement is None:
        return Row(threshold, None, tolerance, "skipped", "not measured in this run")
    problems: list[str] = []
    better = False
    current, baseline = measurement.current, measurement.baseline
    if current is None:
        problems.append("could not be measured")
    else:
        if threshold.min is not None and current < threshold.min:
            problems.append(f"below the floor {_value(threshold.metric, threshold.min)}")
        if threshold.max is not None and current > threshold.max:
            problems.append(f"above the ceiling {_value(threshold.metric, threshold.max)}")
        if baseline is not None:
            delta = current - baseline
            # Rounding noise is not a change: 0.1 + 0.2 must equal 0.3 (`summary_gate`).
            if abs(delta) > tolerance + summary_gate.EPSILON:
                if (delta > 0) == measurement.higher_is_better:
                    better = True
                else:
                    problems.append(
                        f"worse than the baseline by {_change(threshold.metric, abs(delta))} "
                        f"(tolerance {_change(threshold.metric, tolerance)})"
                    )
    note = "; ".join(problems)
    if not threshold.gate:
        return Row(threshold, measurement, tolerance, "report", note or "not gated")
    if problems:
        return Row(threshold, measurement, tolerance, "fail", note)
    return Row(threshold, measurement, tolerance, "better" if better else "pass", "")


def check_all(
    thresholds: Sequence[Threshold], measured: dict[str, Measurement], ran: set[str]
) -> list[Row]:
    """One row per threshold, in the toml's order. `ran` holds what this run
    measured: "transcription", "retrieval", "answers" and "summary.<source>". A
    threshold on something that ran but has no such metric (an unstructured summary has
    no quote match, or a misspelt id) cannot be measured, so it fails instead of
    passing quietly."""
    rows = []
    for t in thresholds:
        source = f"{t.eval}.{t.key}" if t.eval == SUMMARY else t.eval
        m = measured.get(t.id)
        if m is None and source in ran:
            m = Measurement(None, None, 0.0, True)
        rows.append(check(t, m))
    return rows


def failed(rows: Sequence[Row]) -> list[Row]:
    return [r for r in rows if r.status == "fail"]


def _value(metric: str, value: float) -> str:
    """A rate as a percentage, anything else as it is."""
    return f"{value:.2f}" if metric in PLAIN_METRICS else f"{value:.1%}"


def _change(metric: str, value: float) -> str:
    """A change in a rate in percentage points, so 1% -> 2% reads +1.0 pp, not +100%."""
    return f"{value:.2f}" if metric in PLAIN_METRICS else f"{value * 100:.1f} pp"


# --- Measurements from the evals -------------------------------------------


def transcription_measurements(
    report: EvalReport, baseline: EvalReport | None, same_machine: bool
) -> dict[str, Measurement]:
    """Every metric of every key in `report`, by threshold id. A key is compared
    only when the baseline adds up the same fixtures (`transcription.compare`)."""
    changes = (
        {(c.key, c.metric): c for c in compare(report.results, baseline.results)}
        if baseline is not None
        else {}
    )
    out: dict[str, Measurement] = {}
    for key, summary in report.results.items():
        for metric, value in summary.mean.items():
            if metric not in HIGHER_IS_BETTER:
                continue
            change = changes.get((key, metric))
            comparable = change is not None and (same_machine or metric not in TIME_METRICS)
            out[f"{TRANSCRIPTION}.{key}.{metric}"] = Measurement(
                current=value,
                baseline=change.reference if comparable and change else None,
                tolerance=change.tolerance if comparable and change else 0.0,
                higher_is_better=HIGHER_IS_BETTER[metric],
            )
    return out


@dataclass(frozen=True, slots=True)
class SummaryScores:
    """One summary eval's numbers: the judge's action items and, for a structured
    summary, the speaker names (from the judged run), and the match by quote and
    owner of every repeat (`summary_gate`), empty for a free-form summary or a
    baseline saved before the gate."""

    judge: Score
    names: NameScore | None
    quote_repeats: tuple[Score, ...]
    fixtures: frozenset[str]  # the ids the aggregates add up

    def metrics(self) -> dict[str, float | None]:
        out: dict[str, float | None] = {
            "judge_precision": self.judge.precision,
            "judge_recall": self.judge.recall,
        }
        for metric in summary_gate.METRICS:
            values = [
                v for s in self.quote_repeats if (v := summary_gate.value(s, metric)) is not None
            ]
            if self.quote_repeats:
                out[metric] = statistics.fmean(values) if values else None
        if self.names is not None:
            out["names_accuracy"] = self.names.accuracy
            out["names_precision"] = self.names.precision
        return out


def summary_measurements(
    source: str, current: SummaryScores, baseline: SummaryScores | None
) -> dict[str, Measurement]:
    """Every summary metric of one transcript source, by threshold id. The quote
    match is the mean over its repeats, with `summary_gate`'s tolerance (the
    baseline's spread, never below one item); the judge and the names come from
    one run, so their tolerance is the toml's. A baseline over other fixtures (a
    fixture added since) is not compared: only the floors apply until it is saved again."""
    if baseline is not None and baseline.fixtures != current.fixtures:
        baseline = None
    old = baseline.metrics() if baseline is not None else {}
    out = {}
    for metric, value in current.metrics().items():
        tolerance = 0.0
        if metric in summary_gate.METRICS and baseline is not None and baseline.quote_repeats:
            tolerance = summary_gate.tolerance(baseline.quote_repeats, metric)
        out[f"{SUMMARY}.{source}.{metric}"] = Measurement(value, old.get(metric), tolerance, True)
    return out


def retrieval_measurements(
    current: Sequence[QuestionResult], baseline: Sequence[QuestionResult] | None
) -> dict[str, Measurement]:
    """Search's numbers over every question. One machine gives the same ones each time, and
    another can move a fact by a place, so the tolerance is one fact found or lost. A
    baseline over other facts is not compared."""

    def facts(results: Sequence[QuestionResult]) -> list[tuple[str, int]]:
        return [(r.id, len(r.facts)) for r in results]

    def metrics(results: Sequence[QuestionResult]) -> dict[str, float]:
        s = retrieval_score(results)
        at = {f"recall_at_{k}": v for k, v in zip(CUTOFFS, s.recall, strict=True)}
        return {**at, "mrr": s.mrr}

    if baseline is not None and facts(baseline) != facts(current):
        baseline = None
    old = {} if baseline is None else metrics(baseline)
    one = 1 / sum(len(r.facts) for r in current)
    return {
        f"{RETRIEVAL}.all.{metric}": Measurement(value, old.get(metric), one, True)
        for metric, value in metrics(current).items()
    }


def answer_measurements(current: AnswersRun, baseline: AnswersRun | None) -> dict[str, Measurement]:
    """The chat's numbers, each the mean of its rounds. The model does not answer the same
    way twice, so the tolerance is how far apart the baseline's rounds are, and never less
    than one question: a single answer is not a regression. A baseline over other questions
    is not compared."""
    if baseline is not None and baseline.questions != current.questions:
        baseline = None
    now = _by_metric(current)
    old = {} if baseline is None else _by_metric(baseline)
    one = _one_question(current.rounds()[0])
    out = {}
    for metric, values in now.items():
        before = old.get(metric, [])
        spread = max(before) - min(before) if before else 0.0
        out[f"{ANSWERS}.all.{metric}"] = Measurement(
            statistics.fmean(values) if values else None,
            statistics.fmean(before) if before else None,
            max(spread, one.get(metric, 0.0)),
            metric not in COSTS,
        )
    return out


def _by_metric(run: AnswersRun) -> dict[str, list[float]]:
    rounds = [s.metrics() for s in run.scores]
    return {m: [v for r in rounds if (v := r[m]) is not None] for m in rounds[0]}


def _one_question(graded: Sequence[Graded]) -> dict[str, float]:
    """How far a single question can move each metric. The facts of an answer are lost
    together (one that ends as "not found" says none), so for them it is the question with
    the most facts."""
    kinds = [g.question.kind for g in graded]
    facts = [len(g.question.facts) for g in graded if g.question.facts]
    not_found = kinds.count(QuestionKind.NOT_FOUND) + kinds.count(QuestionKind.NO_SUMMARY)
    asked = {
        "correct": len(facts),
        "evidence": len(facts),
        "counts": sum(k in LISTING for k in kinds),
        "refusals": kinds.count(QuestionKind.OFF_TOPIC),
        "not_found": not_found,
    }
    shares = {metric: 1 / n for metric, n in asked.items() if n}
    return shares | ({"facts": max(facts) / sum(facts)} if facts else {})
