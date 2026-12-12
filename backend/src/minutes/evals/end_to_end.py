"""One fixture through the whole pipeline, for `minutes run`: a copy of its
rendering transcribed, the transcript summarized, both scored against the
fixture's ground truth.

The scoring is the evals' own (`transcription.py`, `summary.py`), so one run of
one fixture is directly comparable with their baselines."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from minutes.domain.evaluation import EvalReport, Summary
from minutes.evals.judge import Judge
from minutes.evals.summary import FixtureResult, evaluate
from minutes.evals.transcription import FixtureScore, run_fixture
from minutes.formats.script_json import decode_script
from minutes.ports.summarizer import Summarizer
from minutes.ports.transcriber import Transcriber


@dataclass(frozen=True, slots=True)
class CaseRun:
    key: str  # "<variant>/<case>", the transcription baseline's key
    transcription: FixtureScore
    summary: FixtureResult | None  # None when the summary step was skipped

    def as_report(self, name: str, environment: dict[str, str]) -> EvalReport:
        """The transcription numbers as a one-run `EvalReport`, so the eval's
        comparison and table apply unchanged (aggregates are skipped: they add up
        fixtures this run does not have)."""
        results = {self.key: Summary((self.transcription.metrics(),))}
        return EvalReport(date.today(), name, environment, results)


def run_case(
    key: str,
    source: Path,
    work: Path,
    transcriber: Transcriber,
    summary: tuple[Summarizer, Judge] | None,
    clock: Callable[[], float] = time.perf_counter,
) -> CaseRun:
    """`source` is a rendered fixture (`minutes fixtures render`), never written
    to; `work` is replaced by a copy of it and ends up holding the run's
    transcript.md and summary.md. Raises like `run_fixture`, plus `SummaryError`,
    `JudgeError` and `LLMError` from the summary step."""
    transcription = run_fixture(transcriber, source, work, clock)
    result = None if summary is None else summarize_case(work, *summary)
    return CaseRun(key, transcription, result)


def summarize_case(work: Path, summarizer: Summarizer, judge: Judge) -> FixtureResult:
    """Summarizes the transcript `run_fixture` left in `work`, writes summary.md
    there, and scores its action items against the rendered script."""
    script = decode_script((work / "script.json").read_text(encoding="utf-8"))
    result = evaluate(script, summarizer, judge, lambda _: _meeting_files(work))
    (work / "summary.md").write_text(result.summary, encoding="utf-8")
    return result


def _meeting_files(folder: Path) -> tuple[str, str | None]:
    """(transcript.md, notes.md) as the app would send them to the summarizer."""
    notes = folder / "notes.md"
    return (
        (folder / "transcript.md").read_text(encoding="utf-8"),
        notes.read_text(encoding="utf-8") if notes.exists() else None,
    )
