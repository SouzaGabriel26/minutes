"""`minutes run fixtures/meetings/<id>`: one fixture end to end with one command.

Renders the fixture if it has no rendering yet (an existing one is reused as it
is: render again after changing the script), transcribes a copy of it with
`minutes transcribe`'s pipeline, summarizes the transcript with `minutes
summarize`'s summarizer, scores both against the fixture's ground truth, and
prints the numbers next to the committed baselines. Exits 1 when a step fails or
the transcript's quality is worse than its baseline beyond the measured
tolerance. Time and the summary's scores are reported, not gated: one run is too
noisy to fail on.
"""

import logging
from dataclasses import replace
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.adapters.macos_say import MacOSSay
from minutes.adapters.whisper_cpp import WhisperCpp
from minutes.evals.baseline_json import Scores, decode_scores
from minutes.evals.end_to_end import CaseRun, run_case, summarize_case
from minutes.evals.judge import Judge, JudgeError, LLMJudge
from minutes.evals.ported_pipeline import PortedPipeline
from minutes.evals.report import fixture_lines
from minutes.evals.transcription import FixtureError
from minutes.evals.transcription_cli import BASELINE as TRANSCRIPTION_BASELINE
from minutes.evals.transcription_cli import load_report, machine_environment, print_report
from minutes.fixtures.cli import DEFAULT_RENDER_DIR, REPO, run_render
from minutes.fixtures.render import Variant
from minutes.formats.script_json import decode_script
from minutes.ports.llm import LLMError
from minutes.ports.summarizer import Summarizer, SummaryError
from minutes.ports.transcriber import Transcriber, TranscriptionError
from minutes.summary.cli import DEFAULT_PROMPT
from minutes.summary.summarizer import LLMSummarizer

SUMMARY_BASELINE = REPO / "evals" / "baselines" / "summary.json"
# Under --rendered (gitignored): the run's copy of the fixture, with its outputs
# left to inspect. Apart from the evals' own work folders, so neither clears the other.
WORK_SUBDIR = "run"
NAME = "minutes run"


def run(
    fixture: Annotated[
        Path,
        typer.Argument(help="The fixture's folder, e.g. fixtures/meetings/daily-en, or its id."),
    ],
    variant: Annotated[
        Variant, typer.Option(help="headset, or speakers (system audio leaking into the mic).")
    ] = Variant.HEADSET,
    rendered: Annotated[
        Path,
        typer.Option(help="Folder of `minutes fixtures render`.", show_default="fixtures/rendered"),
    ] = DEFAULT_RENDER_DIR,
    summary: Annotated[
        bool, typer.Option(help="Summarize and score the action items (two claude -p calls).")
    ] = True,
    model: Annotated[str | None, typer.Option(help="Model for the summary's claude -p.")] = None,
    judge_model: Annotated[
        str | None, typer.Option(help="Model for the judge's claude -p.")
    ] = None,
) -> None:
    """Run one fixture end to end (render, transcribe, summarize, score) and compare it
    with the baselines."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    scripts, case = _locate(fixture)
    rendered = rendered if rendered.is_absolute() else REPO / rendered
    source = rendered / variant / case
    if not (source / "script.json").exists():
        # Rendering takes seconds with macOS `say` and is not committed.
        run_render(MacOSSay(), [case], scripts, rendered, [variant])

    summary_steps = None
    if summary:
        summarizer = LLMSummarizer(ClaudeCLI(model=model), DEFAULT_PROMPT.read_text("utf-8"))
        summary_steps = (summarizer, LLMJudge(ClaudeCLI(model=judge_model)))
    worse = run_and_report(
        PortedPipeline(WhisperCpp(), log=_echo),
        summary_steps,
        f"{variant}/{case}",
        source,
        rendered / WORK_SUBDIR / variant / case,
    )
    if worse:
        raise typer.Exit(1)


def run_and_report(
    transcriber: Transcriber,
    summary: tuple[Summarizer, Judge] | None,
    key: str,
    source: Path,
    work: Path,
    transcription_baseline: Path = TRANSCRIPTION_BASELINE,
    summary_baseline: Path = SUMMARY_BASELINE,
) -> bool:
    """Runs the case and prints its report; True when the transcription got worse
    than its baseline or the summary step failed. A failed summary still leaves
    the transcription's numbers printed."""
    typer.echo(f"STATUS Running {key}")
    try:
        result = run_case(key, source, work, transcriber, None)
    except (FixtureError, TranscriptionError, OSError, ValueError) as e:
        _fail(f"{key}: {e}")
    typer.echo(f"\nTranscript in {work}")
    report = result.as_report(NAME, machine_environment())
    # Time is shown, not gated: one run against a three-run mean is too noisy
    # (a cold start, `speech` reaching the network, another job on the machine).
    worse = print_report(
        report, load_report(transcription_baseline), transcription_baseline, gate_time=False
    )
    if summary is None:
        return worse
    typer.echo("\nSTATUS Summarizing")
    try:
        scored = summarize_case(work, *summary)
    except (SummaryError, JudgeError, LLMError, OSError, ValueError) as e:
        typer.echo(f"{key}: summary failed: {e}", err=True)
        return True
    _print_summary(replace(result, summary=scored), summary_baseline)
    return worse


def _print_summary(result: CaseRun, baseline: Path) -> None:
    if result.summary is None:
        return
    # The baseline summarized the ideal transcripts, so a gap here is the
    # transcription's cost as much as the summary's.
    typer.echo(f"\nSummary, compared with {baseline.name} (ideal transcripts)")
    for line in fixture_lines(result.summary, _scores(baseline)):
        typer.echo(line)


def _scores(path: Path) -> Scores | None:
    try:
        return decode_scores(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        typer.echo(f"ignoring {path}: {e}", err=True)
        return None


def _locate(fixture: Path) -> tuple[Path, str]:
    """(scripts folder, case id) from a fixture folder or a bare id."""
    if len(fixture.parts) == 1 and not fixture.is_absolute():
        folder = REPO / "fixtures" / "meetings" / fixture
    else:
        # Relative paths are read from the repository root, since `uv run
        # --directory backend` runs the command from backend/.
        folder = fixture if fixture.is_absolute() else REPO / fixture
    if not (folder / "script.json").exists():
        raise typer.BadParameter(f"{folder} has no script.json", param_hint="FIXTURE")
    if folder.name != decode_script((folder / "script.json").read_text("utf-8")).id:
        # `minutes fixtures render` names the rendering after the script's id.
        raise typer.BadParameter(f"{folder} holds a script with another id", param_hint="FIXTURE")
    return folder.parent, folder.name


def _echo(line: str) -> None:
    # STATUS lines show progress; the rest (per-chunk details, and warnings such as
    # a missing `speech`) go to stderr, so they explain a bad number without
    # mixing into the report.
    typer.echo(line, err=not line.startswith("STATUS "))


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)
