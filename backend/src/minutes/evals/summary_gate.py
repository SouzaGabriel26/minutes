"""The summary eval's gate: the quote match with owners, repeated, against the baseline.

The summarizer is an LLM, so two runs on unchanged code can differ. The eval
therefore summarizes every fixture `k` times and compares the mean of the k
aggregates with the baseline's mean. A drop counts only beyond the tolerance: the
baseline's own run-to-run spread (max - min over its repeats), never below one
item, since a single item moving is the smallest change the counts can show.

Only drops fail: a run better than the baseline passes, and becomes the baseline
only with `--save`. The LLM judge is not gated (PRD 4, #89).
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from minutes.evals.summary import Score

# Precision and recall of the aggregate match by quote and owner.
METRICS = ("quote_precision", "quote_recall")
# Means are compared after rounding noise: 0.1 + 0.2 must not fail against 0.3.
EPSILON = 1e-9


@dataclass(frozen=True, slots=True)
class GateCheck:
    metric: str  # one of METRICS
    reference: float  # the baseline's mean
    current: float  # this run's mean
    tolerance: float

    @property
    def delta(self) -> float:
        return self.current - self.reference

    @property
    def failed(self) -> bool:
        return self.delta < -self.tolerance - EPSILON


def value(score: Score, metric: str) -> float | None:
    if metric == "quote_precision":
        return score.precision
    if metric == "quote_recall":
        return score.recall
    raise ValueError(f"unknown metric {metric!r}")


def one_item(scores: Sequence[Score], metric: str) -> float:
    """What one item weighs in the metric, on the average of `scores`' counts."""
    counts = [s.items if metric == "quote_precision" else s.gold for s in scores]
    mean = statistics.fmean(counts) if counts else 0.0
    return 1 / mean if mean else 0.0


def tolerance(reference: Sequence[Score], metric: str) -> float:
    values = [v for s in reference if (v := value(s, metric)) is not None]
    spread = max(values) - min(values) if values else 0.0
    return max(spread, one_item(reference, metric))


def gate(current: Sequence[Score], reference: Sequence[Score]) -> list[GateCheck]:
    """One check per metric that both sides measured (a summary with no items has no
    precision). Either side empty gives no checks: there is nothing to compare."""
    checks = []
    for metric in METRICS:
        now = [v for s in current if (v := value(s, metric)) is not None]
        ref = [v for s in reference if (v := value(s, metric)) is not None]
        if not now or not ref:
            continue
        checks.append(
            GateCheck(
                metric, statistics.fmean(ref), statistics.fmean(now), tolerance(reference, metric)
            )
        )
    return checks


def gate_lines(checks: Sequence[GateCheck], repeats: int, reference_repeats: int) -> list[str]:
    """The gate's part of the text report."""
    lines = [
        f"Gate: by quote and owner, mean of {repeats} run(s) vs the baseline's "
        f"{reference_repeats}; * = dropped beyond tolerance"
    ]
    for c in checks:
        mark = "*" if c.failed else " "
        lines.append(
            f"{mark} {c.metric:<16} {c.current:.2f} (baseline {c.reference:.2f}, "
            f"{c.delta:+.2f}, tolerance {c.tolerance:.2f})"
        )
    return lines
