"""`minutes eval`'s outputs: a Markdown report and a results file (JSON).

The report opens with the verdict and one table (metric, baseline, now, change,
status), in the order of `evals/thresholds.toml`, then what went wrong per case:
transcription metrics worse than their baseline and wrong turns by cause, and
for each summary source the action items missed or extra by quote and owner (the
gate) and by the judge, and the wrong speaker names; the facts search did not find and the
wrong answers of the chat, next to the whole meeting in the prompt; last, how well the
speaker-name scores predict a right name (`calibration.py`).

The results file holds the gate's rows and every eval's full run, in the
baselines' own formats (`formats/eval_json.py`, `evals/baseline_json.py`), so a
run can be compared or re-baselined later without running it again.
"""

import json
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, JsonValue

from minutes.domain.evaluation import EvalReport
from minutes.evals.answers_cli import comparison_lines, problem_lines
from minutes.evals.answers_json import AnswersRun, encode_answers
from minutes.evals.attribution import ERROR_CAUSES
from minutes.evals.baseline_json import encode_run
from minutes.evals.calibration import calibrate, calibration_lines
from minutes.evals.gate import PLAIN_METRICS, Measurement, Row, failed
from minutes.evals.retrieval_cli import TODAY, RetrievalRun, miss_lines
from minutes.evals.retrieval_json import encode_retrieval
from minutes.evals.summary import Run
from minutes.evals.thresholds import TRANSCRIPTION
from minutes.formats.eval_json import encode_report
from minutes.formats.timestamps import format_iso

SCHEMA_VERSION = 1
# Fixture-level transcription metrics listed under "Failures per case".
CASE_METRICS = ("wer", "wer_you", "wer_them", "speaker_accuracy", "side_accuracy")


@dataclass(frozen=True, slots=True)
class EvalRun:
    created_at: datetime
    rows: tuple[Row, ...]
    transcription: EvalReport | None  # None when the transcription eval was skipped
    # Fixture-level transcription measurements, by threshold id ("transcription.<case>.<metric>").
    case_measurements: dict[str, Measurement]
    summaries: dict[str, Run]  # transcript source ("ideal", "headset", ...) -> its run
    errors: tuple[str, ...] = ()  # steps that failed (a fixture that could not be summarized)
    retrieval: RetrievalRun | None = None
    answers: AnswersRun | None = None
    chat_errors: tuple[str, ...] = ()  # why search or the answers could not be measured

    @property
    def passed(self) -> bool:
        return not failed(self.rows) and not self.errors and not self.chat_errors


# --- Markdown -----------------------------------------------------------------


def markdown(run: EvalRun) -> str:
    gated = [r for r in run.rows if r.threshold.gate and r.status != "skipped"]
    failures = failed(run.rows)
    verdict = "PASS" if run.passed else "FAIL"
    lines = [
        "# Eval report",
        "",
        f"**{verdict}**: {len(gated) - len(failures)} of {len(gated)} gated metrics within "
        f"their thresholds, {format_iso(run.created_at)}"
        + (f", on {_machine(run.transcription)}" if run.transcription else "")
        + ".",
    ]
    if errors := (*run.errors, *run.chat_errors):
        lines += ["", "Steps that failed:", *(f"- {e}" for e in errors)]
    lines += [
        "",
        "| Metric | Baseline | Now | Change | Tolerance | Threshold | Status |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    lines += [_row(r) for r in run.rows]
    notes = [r for r in run.rows if r.status in ("fail", "report") and r.note != "not gated"]
    if notes:
        lines.append("")
        lines += [f"- `{r.threshold.id}`: {r.note}" for r in notes]
    lines += ["", "## Failures per case"]
    cases = _transcription_cases(run) + _summary_cases(run) + _chat_cases(run)
    lines += cases or ["", "None."]
    lines += _name_confidence(run)
    return "\n".join(lines) + "\n"


def _name_confidence(run: EvalRun) -> list[str]:
    """How well the name scores predict a right name, per source with names (#95)."""
    out: list[str] = []
    for source, summary_run in run.summaries.items():
        named = [n for f in summary_run.fixtures for n in f.named]
        if any(n.score is not None for n in named):
            out += ["", f"### On {source} transcripts", "", *calibration_lines(calibrate(named))]
    return ["", "## Speaker-name confidence", *out] if out else []


_STATUS = {"pass": "pass", "better": "better", "fail": "**FAIL**", "report": "report only"}


def _row(r: Row) -> str:
    t, m = r.threshold, r.measurement
    floor = f"≥ {_fmt(t.metric, t.min)}" if t.min is not None else ""
    floor = f"≤ {_fmt(t.metric, t.max)}" if t.max is not None else floor
    if m is None:
        cells = ["", "", "", "", floor, "skipped"]
    else:
        delta = r.delta
        cells = [
            _fmt(t.metric, m.baseline),
            _fmt(t.metric, m.current),
            "" if delta is None else _signed(t.metric, delta),
            "" if m.baseline is None else f"±{_signed(t.metric, r.tolerance).lstrip('+')}",
            floor,
            _STATUS.get(r.status, r.status),
        ]
    return f"| `{t.id}` | " + " | ".join(cells) + " |"


def _transcription_cases(run: EvalRun) -> list[str]:
    report = run.transcription
    if report is None:
        return []
    lines: list[str] = []
    for key, summary in report.results.items():
        if "/" not in key:  # aggregates are in the table
            continue
        found = []
        for metric in CASE_METRICS:
            m = run.case_measurements.get(f"{TRANSCRIPTION}.{key}.{metric}")
            if m is None or m.current is None or m.baseline is None:
                continue
            delta = m.current - m.baseline
            if abs(delta) > m.tolerance and (delta > 0) != m.higher_is_better:
                found.append(
                    f"{metric} {_fmt(metric, m.baseline)} → {_fmt(metric, m.current)} "
                    f"(tolerance ±{_signed(metric, m.tolerance).lstrip('+')})"
                )
        causes = [
            f"{c} {summary.mean[c]:.1%}" for c in ERROR_CAUSES if summary.mean.get(c, 0.0) > 0
        ]
        if found or causes:
            lines.append(f"- **{key}**")
            lines += [f"  - worse: {f}" for f in found]
            if causes:
                lines.append(f"  - wrong turns by cause (share of turns): {', '.join(causes)}")
    return ["", "### Transcription", "", *lines] if lines else []


def _summary_cases(run: EvalRun) -> list[str]:
    out: list[str] = []
    for source, summary_run in run.summaries.items():
        lines: list[str] = []
        for f in summary_run.fixtures:
            items: list[str] = []
            if f.quotes is not None:
                # The gate's match (by quote and owner), then the judge's, which is reported.
                wrong_owner = set(f.quotes.owner_misses)
                items += [
                    f"missed: {m}"
                    + (" (quoted, but under another owner)" if m in wrong_owner else "")
                    for m in f.quotes.owned.missed
                ]
                items += [f"extra: {e}" for e in f.quotes.owned.extra]
                prefix = "judge "
            else:
                prefix = ""
            items += [f"{prefix}missed: {m}" for m in f.action_items.missed]
            items += [f"{prefix}extra: {e}" for e in f.action_items.extra]
            items += [
                f"wrong name: {n.label} named {n.name} (score {n.score}, "
                f"{'shown' if n.shown else 'hidden'}), is {n.person or 'unknown'}"
                for n in f.named
                if n.name is not None and not n.right
            ]
            if items:
                lines.append(f"- **{f.id}**")
                lines += [f"  - {i}" for i in items]
        if lines:
            out += ["", f"### Summary on {source} transcripts", "", *lines]
    return out


def _chat_cases(run: EvalRun) -> list[str]:
    out: list[str] = []
    if run.retrieval is not None and (misses := miss_lines(run.retrieval)):
        out += ["", "### Search", "", *(f"- {m}" for m in misses)]
    if run.answers is None:
        return out
    if wrong := problem_lines(run.answers):
        out += ["", "### Answers", "", *(f"- {w}" for w in wrong)]
    if compared := comparison_lines(run.answers):
        out += ["", "### Searching against the whole meeting in the prompt", ""]
        out += [compared[0], "", "```", *compared[1:], "```"]
    return out


def _machine(report: EvalReport) -> str:
    return ", ".join(report.environment.values()) or "an unknown machine"


def _fmt(metric: str, value: float | None) -> str:
    if value is None:
        return "–"
    if metric == "seconds":
        return f"{value:.0f} s"
    if metric == "tokens":
        return f"{value:,.0f}"
    if metric in PLAIN_METRICS:
        return f"{value:.2f}"
    return f"{value:.1%}"


def _signed(metric: str, value: float) -> str:
    if metric in PLAIN_METRICS:
        return ("+" if value >= 0 else "") + _fmt(metric, value)
    return f"{value * 100:+.1f} pp"


# --- Results file -------------------------------------------------------------


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class RowJson(_Model):
    id: str
    gated: bool
    status: str
    note: str
    current: float | None
    baseline: float | None
    delta: float | None
    tolerance: float
    min: float | None
    max: float | None


class ResultsJson(_Model):
    schema_version: int
    created_at: str
    passed: bool
    errors: list[str]
    metrics: list[RowJson]
    # The runs in their baseline formats: `formats/eval_json.py`, `evals/baseline_json.py`.
    transcription: JsonValue
    summary: dict[str, JsonValue]
    retrieval: JsonValue
    answers: JsonValue


def encode_results(run: EvalRun) -> str:
    def rounded(value: float | None) -> float | None:
        return None if value is None else round(value, 4)

    model = ResultsJson(
        schema_version=SCHEMA_VERSION,
        created_at=format_iso(run.created_at),
        passed=run.passed,
        errors=[*run.errors, *run.chat_errors],
        metrics=[
            RowJson(
                id=r.threshold.id,
                gated=r.threshold.gate,
                status=r.status,
                note=r.note,
                current=rounded(r.measurement.current) if r.measurement else None,
                baseline=rounded(r.measurement.baseline) if r.measurement else None,
                delta=rounded(r.delta),
                tolerance=round(r.tolerance, 4),
                min=r.threshold.min,
                max=r.threshold.max,
            )
            for r in run.rows
        ],
        transcription=(
            None if run.transcription is None else json.loads(encode_report(run.transcription))
        ),
        summary={source: json.loads(encode_run(r)) for source, r in run.summaries.items()},
        retrieval=(
            None
            if run.retrieval is None
            else json.loads(encode_retrieval(TODAY, run.retrieval.results, run.created_at))
        ),
        answers=(
            None if run.answers is None else json.loads(encode_answers(run.answers, run.created_at))
        ),
    )
    return model.model_dump_json(indent=2) + "\n"
