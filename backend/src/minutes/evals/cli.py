"""`minutes eval summary`: today's summary scored against the fixtures' ground truth."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.adapters.summarize_script import SummarizeScript
from minutes.domain.script import MeetingScript
from minutes.evals.audio_prep_cli import audio_prep
from minutes.evals.baseline_json import Scores, decode_scores, encode_run
from minutes.evals.ideal_transcript import ideal_files
from minutes.evals.judge import Judge, JudgeError, LLMJudge
from minutes.evals.report import report_lines
from minutes.evals.summary import FixtureResult, Run, evaluate
from minutes.evals.transcription_cli import transcription
from minutes.formats.script_json import decode_script
from minutes.ports.llm import LLMError
from minutes.ports.summarizer import Summarizer, SummaryError
from minutes.summary.cli import DEFAULT_PROMPT
from minutes.summary.summarizer import LLMSummarizer

# backend/src/minutes/evals/cli.py -> the repository root (the package only runs
# from the checkout, like `minutes fixtures`).
REPO = Path(__file__).resolve().parents[4]
DEFAULT_SCRIPTS = REPO / "fixtures" / "meetings"
BASELINES = REPO / "evals" / "baselines"
# The summaries of the last run, to read when a number looks wrong. Gitignored:
# they change on every run and the baseline already has what was missed or extra.
SUMMARIES_DIR = REPO / "evals" / "runs" / "summary"


class SummarizerChoice(StrEnum):
    script = "script"  # scripts/summarize.sh, what the app runs today
    backend = "backend"  # `minutes summarize`'s summarizer, the port (#19)


app = typer.Typer(help="Score the pipeline against the fixtures.", no_args_is_help=True)
app.command()(transcription)
app.command(name="audio-prep")(audio_prep)


@app.command()
def summary(
    cases: Annotated[
        list[str] | None, typer.Argument(help="Case ids. Default: every script.")
    ] = None,
    scripts: Annotated[
        Path, typer.Option("--scripts", help="Folder of fixture scripts.", show_default=False)
    ] = DEFAULT_SCRIPTS,
    transcripts: Annotated[
        Path | None,
        typer.Option(
            "--transcripts",
            help="Folder of transcribed meetings (<dir>/<case>/transcript.md, e.g. "
            "fixtures/rendered/headset). Default: ideal transcripts built from the scripts.",
        ),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            help="Baseline file. Default: evals/baselines/summary.json for ideal transcripts, "
            "summary.<folder>.json next to it with --transcripts.",
            show_default=False,
        ),
    ] = None,
    save: Annotated[
        bool, typer.Option(help="Write the baseline file after a complete run.")
    ] = True,
    judge_model: Annotated[
        str | None, typer.Option(help="Model for the judge's claude -p.")
    ] = None,
    summarizer: Annotated[
        SummarizerChoice,
        typer.Option(
            help="script: scripts/summarize.sh. backend: the summarizer of `minutes summarize`."
        ),
    ] = SummarizerChoice.script,
) -> None:
    """Summarize every fixture (with scripts/summarize.sh by default) and score its action items
    against the ground truth with an LLM judge (claude -p).

    Relative paths are read from the repository root, since `uv run --directory
    backend` runs the command from backend/."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    transcripts = transcripts and _from_repo(transcripts)
    if out is None:
        # One file per transcript source, so a run on real transcripts never
        # replaces (or is compared with) the ideal-transcript baseline.
        name = "summary.json" if transcripts is None else f"summary.{transcripts.name}.json"
        out = BASELINES / name
    run_summary_eval(
        _summarizer(summarizer),
        LLMJudge(ClaudeCLI(model=judge_model)),
        cases,
        _from_repo(scripts),
        transcripts,
        _from_repo(out),
        save=save,
        summaries_dir=SUMMARIES_DIR,
    )


def run_summary_eval(
    summarizer: Summarizer,
    judge: Judge,
    cases: list[str] | None,
    scripts: Path,
    transcripts: Path | None,
    out: Path,
    *,
    save: bool,
    summaries_dir: Path | None,
) -> None:
    paths = (
        [scripts / c / "script.json" for c in cases]
        if cases
        else sorted(scripts.glob("*/script.json"))
    )
    if not paths:
        typer.echo(f"no scripts in {scripts}", err=True)
        raise typer.Exit(1)
    source = ideal_files if transcripts is None else _read_transcripts(transcripts)
    if summaries_dir is not None:
        # A fixture that fails this run must not leave the last run's summary behind.
        for old in summaries_dir.glob("*.md"):
            old.unlink()

    results: list[FixtureResult] = []
    failed = 0
    for path in paths:
        try:
            script = decode_script(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            typer.echo(f"{path}: {e}", err=True)
            failed += 1
            continue
        typer.echo(f"STATUS Evaluating {script.id}")
        try:
            result = evaluate(script, summarizer, judge, source)
        except (OSError, SummaryError, JudgeError, LLMError) as e:
            typer.echo(f"{script.id}: {e}", err=True)
            failed += 1
            continue
        results.append(result)
        if summaries_dir is not None:
            summaries_dir.mkdir(parents=True, exist_ok=True)
            (summaries_dir / f"{script.id}.md").write_text(result.summary, encoding="utf-8")

    previous = _previous(out)
    typer.echo("")
    for line in report_lines(results, previous):
        typer.echo(line)

    if failed:
        typer.echo(f"\n{failed} fixture(s) failed; {out} left unchanged", err=True)
        raise typer.Exit(1)
    if not save:
        return
    if cases:
        # A baseline covers the whole dataset; a subset would hide the other fixtures.
        typer.echo(f"\nran a subset of the fixtures; {out} left unchanged")
        return
    models = {r.judge_model for r in results if r.judge_model}
    run = Run(
        created_at=datetime.now(UTC).replace(microsecond=0),
        transcripts="ideal" if transcripts is None else _display(transcripts),
        judge_model=", ".join(sorted(models)) or None,
        fixtures=tuple(results),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(encode_run(run), encoding="utf-8")
    tmp.replace(out)
    typer.echo(f"\nwrote {out}")


def _summarizer(choice: SummarizerChoice) -> Summarizer:
    if choice is SummarizerChoice.backend:
        return LLMSummarizer(ClaudeCLI(), DEFAULT_PROMPT.read_text(encoding="utf-8"))
    return SummarizeScript(REPO / "scripts" / "summarize.sh")


def _read_transcripts(folder: Path) -> Callable[[MeetingScript], tuple[str, str | None]]:
    def read(script: MeetingScript) -> tuple[str, str | None]:
        meeting = folder / script.id
        transcript = meeting / "transcript.md"
        if not transcript.exists():
            raise OSError(f"{transcript} not found: transcribe the rendered fixture first")
        notes = meeting / "notes.md"
        return (
            transcript.read_text(encoding="utf-8"),
            notes.read_text(encoding="utf-8") if notes.exists() else None,
        )

    return read


def _previous(out: Path) -> Scores | None:
    if not out.exists():
        return None
    try:
        return decode_scores(out.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        typer.echo(f"cannot read the previous run in {out}: {e}", err=True)
        return None


def _from_repo(path: Path) -> Path:
    return path if path.is_absolute() else REPO / path


def _display(path: Path) -> str:
    """Repo-relative when inside the repo, so the baseline names no home folder."""
    try:
        return str(path.resolve().relative_to(REPO))
    except ValueError:
        return path.name
