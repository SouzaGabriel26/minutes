"""How well the speaker-name scores predict a right name (#95).

Each inferred name has a score, and `summary.names.SHOW_NAME` decides which are
shown. A score is useful when it is calibrated (names scored 0.8 are right about
80% of the time) and when a threshold on it separates right names from wrong
ones. This measures both on the summary eval's names, so the threshold and the
score's weights can be chosen from data instead of by hand:

- Brier score: the mean of (score - right)^2 over every scored name; 0 is
  perfect, 0.25 is what a constant 0.5 gets.
- Buckets: per score range, how many names and how many were right.
- Sweep: name accuracy and precision if the threshold were each of THRESHOLDS.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from minutes.evals.names import NamedLabel
from minutes.summary.names import SHOW_NAME

THRESHOLDS = (0.5, 0.6, 0.7, SHOW_NAME, 0.8, 0.9)
# Score ranges [low, high); the last one includes 1.0.
BUCKETS = ((0.0, 0.5), (0.5, 0.75), (0.75, 0.9), (0.9, 1.0))


@dataclass(frozen=True, slots=True)
class Bucket:
    low: float
    high: float
    names: int
    right: int


@dataclass(frozen=True, slots=True)
class Cut:
    threshold: float
    shown: int
    right: int
    labels: int  # labels that have a person, as in `NameScore`

    @property
    def accuracy(self) -> float | None:
        return self.right / self.labels if self.labels else None

    @property
    def precision(self) -> float | None:
        return self.right / self.shown if self.shown else None


@dataclass(frozen=True, slots=True)
class Calibration:
    scored: int  # names with a score
    brier: float | None
    buckets: tuple[Bucket, ...]
    sweep: tuple[Cut, ...]


def calibrate(named: Iterable[NamedLabel]) -> Calibration:
    labels = list(named)
    scored = [n for n in labels if n.name is not None and n.score is not None]
    with_person = sum(1 for n in labels if n.person is not None)
    brier = (
        sum((n.score - (1.0 if n.right else 0.0)) ** 2 for n in scored if n.score is not None)
        / len(scored)
        if scored
        else None
    )
    buckets = []
    for low, high in BUCKETS:
        inside = [n for n in scored if _within(n.score, low, high)]
        buckets.append(Bucket(low, high, len(inside), sum(1 for n in inside if n.right)))
    sweep = []
    for t in THRESHOLDS:
        shown = [n for n in scored if n.score is not None and n.score >= t]
        sweep.append(Cut(t, len(shown), sum(1 for n in shown if n.right), with_person))
    return Calibration(len(scored), brier, tuple(buckets), tuple(sweep))


def calibration_lines(c: Calibration) -> Sequence[str]:
    """Markdown: the Brier score, the buckets and the threshold sweep."""
    if not c.scored:
        return ["No scored names."]
    lines = [
        f"{c.scored} scored names, Brier score {c.brier:.3f} (0 is perfect, 0.25 a coin flip).",
        "",
        "| score | names | right |",
        "|---|---|---|",
    ]
    for b in c.buckets:
        close = "]" if b.high >= 1.0 else ")"
        rate = f" ({b.right / b.names:.0%})" if b.names else ""
        lines.append(f"| [{b.low:.2f}, {b.high:.2f}{close} | {b.names} | {b.right}{rate} |")
    lines += ["", "| show at | accuracy | precision | shown |", "|---|---|---|---|"]
    for cut in c.sweep:
        mark = " (now)" if cut.threshold == SHOW_NAME else ""
        lines.append(
            f"| ≥ {cut.threshold:.2f}{mark} | {_pct(cut.accuracy)} | {_pct(cut.precision)} "
            f"| {cut.shown} |"
        )
    return lines


def _within(score: float | None, low: float, high: float) -> bool:
    if score is None:
        return False
    return low <= score < high or (high >= 1.0 and score == 1.0)


def _pct(value: float | None) -> str:
    return "–" if value is None else f"{value:.0%}"
