"""`minutes eval` with no subcommand: the whole pipeline measured and gated. It is
the callback of `evals/cli.py`'s app, registered here.

It runs the transcription eval on every rendered fixture, then the summary eval
on the transcripts that run just made and on ideal transcripts (the sources in
`evals/thresholds.toml`), checks every metric of the toml against its baseline
and its floor (`gate.py`), writes a Markdown report and a results file
(`eval_report.py`), prints the report, and exits 1 when a gated metric fails or
a step fails. It never writes a baseline: re-baselining is deliberate, with the
parts' `--save` (`minutes eval transcription`, `minutes eval summary`).
"""

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.evals import transcription_cli
from minutes.evals.baseline_json import decode_aggregate, decode_quote_repeats
from minutes.evals.cli import app, read_transcripts, run_summaries, summarizer
from minutes.evals.eval_report import EvalRun, encode_results, markdown
from minutes.evals.gate import (
    Measurement,
    SummaryScores,
    check_all,
    summary_measurements,
    transcription_measurements,
)
from minutes.evals.ideal_transcript import ideal_files
from minutes.evals.judge import Judge, LLMJudge
from minutes.evals.summary import Run, Transcript, aggregate, aggregate_names
from minutes.evals.thresholds import IDEAL, SUMMARY, TRANSCRIPTION, Thresholds, decode_thresholds
from minutes.fixtures.cli import DEFAULT_RENDER_DIR, REPO
from minutes.fixtures.render import Variant
from minutes.formats.eval_json import encode_report
from minutes.ports.summarizer import Summarizer
from minutes.ports.transcriber import Transcriber

THRESHOLDS = REPO / "evals" / "thresholds.toml"
BASELINES = REPO / "evals" / "baselines"
SCRIPTS = REPO / "fixtures" / "meetings"
# Gitignored, like the parts' last runs: the report, the results file and the summaries.
REPORT_DIR = REPO / "evals" / "runs" / "eval"
REPORT_NAME = "report.md"
RESULTS_NAME = "results.json"


@app.callback(invoke_without_command=True)
def eval_all(
    ctx: typer.Context,
    rendered: Annotated[
        Path,
        typer.Option(help="Folder of `minutes fixtures render`.", show_default="fixtures/rendered"),
    ] = DEFAULT_RENDER_DIR,
    runs: Annotated[
        int, typer.Option(min=1, help="Times each fixture is transcribed.")
    ] = transcription_cli.DEFAULT_RUNS,
    summary: Annotated[
        bool, typer.Option(help="Run the summary eval too (claude -p, two calls per fixture).")
    ] = True,
    thresholds: Annotated[
        Path, typer.Option(help="Thresholds file.", show_default="evals/thresholds.toml")
    ] = THRESHOLDS,
    report_dir: Annotated[
        Path,
        typer.Option(help="Where report.md and results.json go.", show_default="evals/runs/eval"),
    ] = REPORT_DIR,
    repeats: Annotated[
        int,
        typer.Option(
            min=1,
            help="Times every fixture is summarized per source; the quote gate compares the "
            "mean, the judge scores the first run only.",
        ),
    ] = 1,
    judge_model: Annotated[
        str | None, typer.Option(help="Model for the judge's claude -p.")
    ] = None,
) -> None:
    """Run the transcription and summary evals, gate them on evals/thresholds.toml and
    write a report. Exits 1 below the thresholds.

    Its options go before a subcommand's name; `minutes eval transcription` and
    `minutes eval summary` run one part alone."""
    if ctx.invoked_subcommand is not None:
        return
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    rendered, thresholds, report_dir = (_from_repo(p) for p in (rendered, thresholds, report_dir))
    try:
        gates = decode_thresholds(thresholds.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        typer.echo(f"{thresholds}: {e}", err=True)
        raise typer.Exit(1) from e
    steps = (summarizer(), LLMJudge(ClaudeCLI(model=judge_model))) if summary else None
    run = run_all(
        transcription_cli._transcriber([]),
        steps,
        gates,
        rendered,
        runs,
        report_dir,
        BASELINES,
        SCRIPTS,
        repeats=repeats,
    )
    if not run.passed:
        raise typer.Exit(1)


def run_all(
    transcriber: Transcriber,
    summary: tuple[Summarizer, Judge] | None,
    gates: Thresholds,
    rendered: Path,
    runs: int,
    report_dir: Path,
    baselines: Path,
    scripts: Path,
    *,
    repeats: int = 1,
) -> EvalRun:
    """Runs both evals, writes the report and the results file to `report_dir`,
    prints the report and returns the run. Exits 1 (typer.Exit) when the
    transcription eval cannot run at all."""
    created_at = datetime.now(UTC).replace(microsecond=0)
    work = rendered / transcription_cli.WORK_SUBDIR
    fixtures = transcription_cli.rendered_fixtures(rendered, None, list(Variant))
    report = transcription_cli.run_eval(
        transcriber, transcription_cli.TRANSCRIBER_NAME, fixtures, work, runs
    )
    (work / transcription_cli.LAST_RUN_NAME).write_text(encode_report(report), encoding="utf-8")
    reference = transcription_cli.load_report(baselines / "transcription.json")
    same = reference is not None and transcription_cli.same_machine(
        reference.environment, report.environment
    )
    measured = transcription_measurements(report, reference, same)
    ran = {TRANSCRIPTION}

    summaries: dict[str, Run] = {}
    errors: list[str] = []
    if summary is not None:
        paths = sorted(scripts.glob("*/script.json"))
        for source in gates.summary_sources:
            typer.echo(f"STATUS Summarizing on {source} transcripts")
            if source == IDEAL:
                read: Transcript = ideal_files
            elif (work / source).is_dir():
                read = read_transcripts(work / source)
            else:
                errors.append(f"summary on {source}: no such variant was transcribed")
                continue
            done = run_summaries(*summary, paths, read, report_dir / "summaries" / source, repeats)
            errors += [f"summary on {source}: {e}" for e in done.errors]
            if not done.results:
                continue
            results = done.results
            judges = {r.judge_model for r in results if r.judge_model}
            models = {r.summary_model for r in results if r.summary_model}
            summaries[source] = Run(
                created_at=created_at,
                transcripts=IDEAL if source == IDEAL else f"fixtures/rendered/eval/{source}",
                judge_model=", ".join(sorted(judges)) or None,
                fixtures=tuple(results),
                summary_model=", ".join(sorted(models)) or None,
                quote_repeats=done.quote_repeats,
            )
            now = SummaryScores(
                aggregate(results),
                aggregate_names(results),
                done.quote_repeats,
                frozenset(r.id for r in results),
            )
            name = "summary.json" if source == IDEAL else f"summary.{source}.json"
            measured |= summary_measurements(source, now, _summary_baseline(baselines / name))
            ran.add(f"{SUMMARY}.{source}")

    run = EvalRun(
        created_at=created_at,
        rows=tuple(check_all(gates.metrics, measured, ran)),
        transcription=report,
        case_measurements=_cases(measured),
        summaries=summaries,
        errors=tuple(errors),
    )
    text = markdown(run)
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / REPORT_NAME).write_text(text, encoding="utf-8")
    (report_dir / RESULTS_NAME).write_text(encode_results(run), encoding="utf-8")
    typer.echo("")
    typer.echo(text)
    typer.echo(f"wrote {report_dir / REPORT_NAME} and {RESULTS_NAME}")
    return run


def _cases(measured: dict[str, Measurement]) -> dict[str, Measurement]:
    """The per-fixture transcription measurements ("transcription.<variant>/<case>.<metric>")."""
    return {k: m for k, m in measured.items() if k.startswith(f"{TRANSCRIPTION}.") and "/" in k}


def _summary_baseline(path: Path) -> SummaryScores | None:
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8")
        judge, names, fixtures = decode_aggregate(text)
        return SummaryScores(judge, names, decode_quote_repeats(text), fixtures)
    except (OSError, ValueError) as e:
        typer.echo(f"ignoring {path}: {e}", err=True)
        return None


def _from_repo(path: Path) -> Path:
    return path if path.is_absolute() else REPO / path
