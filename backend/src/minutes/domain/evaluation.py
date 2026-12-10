"""Eval results: named metrics measured over several runs of the same input."""

import statistics
from dataclasses import dataclass
from datetime import date

Metrics = dict[str, float]  # metric name -> value, e.g. {"wer": 0.07}


@dataclass(frozen=True, slots=True)
class Summary:
    """One fixture, or an aggregate of several, over every run of an eval."""

    runs: tuple[Metrics, ...]

    @property
    def mean(self) -> Metrics:
        return {m: statistics.fmean(r[m] for r in self.runs) for m in self._names()}

    @property
    def spread(self) -> Metrics:
        """max - min across runs: the run-to-run variance."""
        return {
            m: max(r[m] for r in self.runs) - min(r[m] for r in self.runs) for m in self._names()
        }

    def _names(self) -> list[str]:
        return list(self.runs[0]) if self.runs else []


@dataclass(frozen=True, slots=True)
class EvalReport:
    date: date
    transcriber: str  # what produced the output, e.g. "scripts/transcribe.sh"
    environment: dict[str, str]  # what the numbers depend on: machine, model
    results: dict[str, Summary]  # "<variant>/<case>", "<variant>" or "all"
