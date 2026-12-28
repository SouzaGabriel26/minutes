"""`minutes eval summary`: `minutes summarize`'s summary scored against the fixtures'
ground truth, and gated on the match by quote and owner (`summary_gate`)."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.domain.script import MeetingScript
from minutes.evals.answers_cli import answers
from minutes.evals.baseline_json import (
    Scores,
    decode_quote_repeats,
    decode_scores,
    encode_run,
)
from minutes.evals.ideal_transcript import ideal_files
from minutes.evals.judge import Judge, JudgeError, LLMJudge
from minutes.evals.memory import memory
from minutes.evals.report import report_lines
from minutes.evals.retrieval_cli import retrieval
from minutes.evals.summary import (
    FixtureResult,
    QuoteResult,
    Run,
    Score,
    Transcript,
    aggregate_quote_results,
    evaluate,
    evaluate_quotes,
)
from minutes.evals.summary_gate import gate, gate_lines
from minutes.evals.transcription_cli import transcription
from minutes.formats.script_json import decode_script
from minutes.ports.llm import LLMError
from minutes.ports.summarizer import Summarizer, SummaryError
from minutes.summary.cli import DEFAULT_PROMPT
from minutes.summary.summarizer import MAX_ATTEMPTS, LLMSummarizer

# backend/src/minutes/evals/cli.py -> the repository root (the package only runs
# from the checkout, like `minutes fixtures`).
REPO = Path(__file__).resolve().parents[4]
DEFAULT_SCRIPTS = REPO / "fixtures" / "meetings"
BASELINES = REPO / "evals" / "baselines"
# The summaries of the last run, to read when a number looks wrong. Gitignored:
# they change on every run and the baseline already has what was missed or extra.
SUMMARIES_DIR = REPO / "evals" / "runs" / "summary"


class SummaryStep(StrEnum):
    """A summary step `--without` turns off, to measure what it is worth (ablation)."""

    CORRECTION = "correction"  # the second call that fixes quotes that failed the check
    NOTES = "notes"  # the user's notes, sent before the transcript


app = typer.Typer(
    help="Score the pipeline against the fixtures: transcription, summary, search and the "
    "chat's answers, gated on evals/thresholds.toml, or one part with a subcommand."
)
app.command()(transcription)
app.command()(retrieval)
app.command()(answers)
app.command()(memory)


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
            "fixtures/rendered/eval/headset). Default: ideal transcripts built from the scripts.",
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
        bool,
        typer.Option(
            help="Write this run as the baseline after a complete run, even when it is worse: "
            "re-baselining after a deliberate change is what --save is for."
        ),
    ] = False,
    judge_model: Annotated[
        str | None, typer.Option(help="Model for the judge's claude -p.")
    ] = None,
    repeats: Annotated[
        int,
        typer.Option(
            min=1,
            help="Times every fixture is summarized. The gate compares the mean; the judge "
            "scores the first run only. Save a baseline with several (e.g. 5), so its spread "
            "is measured.",
        ),
    ] = 1,
    without: Annotated[
        list[SummaryStep] | None,
        typer.Option(
            "--without",
            help="Turn a step off to measure what it is worth (repeatable). Reported, not gated.",
        ),
    ] = None,
) -> None:
    """Summarize every fixture with `minutes summarize`'s summarizer, match its action items
    to the ground truth by quote and owner (the gate) and with an LLM judge (claude -p,
    reported). Exits 1 when the match drops below the baseline beyond its tolerance.

    Relative paths are read from the repository root, since `uv run --directory
    backend` runs the command from backend/."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    ablated = set(without or [])
    if save and ablated:
        raise typer.BadParameter("--save records the full summary; drop --without")
    transcripts = transcripts and _from_repo(transcripts)
    if out is None:
        # One file per transcript source, so a run on real transcripts never
        # replaces (or is compared with) the ideal-transcript baseline.
        name = "summary.json" if transcripts is None else f"summary.{transcripts.name}.json"
        out = BASELINES / name
    run_summary_eval(
        summarizer(1 if SummaryStep.CORRECTION in ablated else MAX_ATTEMPTS),
        LLMJudge(ClaudeCLI(model=judge_model)),
        cases,
        _from_repo(scripts),
        transcripts,
        _from_repo(out),
        save=save,
        summaries_dir=SUMMARIES_DIR,
        repeats=repeats,
        without_notes=SummaryStep.NOTES in ablated,
        ablated=bool(ablated),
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
    repeats: int = 1,
    without_notes: bool = False,
    ablated: bool = False,
) -> None:
    paths = (
        [scripts / c / "script.json" for c in cases]
        if cases
        else sorted(scripts.glob("*/script.json"))
    )
    if not paths:
        typer.echo(f"no scripts in {scripts}", err=True)
        raise typer.Exit(1)
    source = ideal_files if transcripts is None else read_transcripts(transcripts)
    if without_notes:
        source = _no_notes(source)
    summarized = run_summaries(summarizer, judge, paths, source, summaries_dir, repeats)
    for error in summarized.errors:
        typer.echo(error, err=True)
    results, current, failed = summarized.results, summarized.quote_repeats, len(summarized.errors)

    previous = _previous(out)
    reference = _previous_repeats(out)
    typer.echo("")
    for line in report_lines(results, previous):
        typer.echo(line)

    if failed:
        typer.echo(f"\n{failed} fixture run(s) failed; {out} left unchanged", err=True)
        raise typer.Exit(1)

    checks = []
    if cases:
        # The baseline covers the whole dataset; a subset is not comparable with it.
        typer.echo("\nran a subset of the fixtures: not gated")
    elif not current:
        typer.echo("\nthe summaries are not structured (no quotes): not gated")
    elif not reference:
        typer.echo(f"\n{out} has no runs by quote and owner to gate on: save one with --save")
    else:
        checks = gate(current, reference)
        typer.echo("")
        for line in gate_lines(checks, len(current), len(reference)):
            typer.echo(line)

    if save:
        if cases:
            typer.echo(f"\nran a subset of the fixtures; {out} left unchanged")
        else:
            _write(out, results, current, transcripts)
    if ablated:
        # Without a step the run is expected to differ: the table is the result.
        typer.echo("\nablation (--without): reported, not gated")
    elif any(c.failed for c in checks):
        raise typer.Exit(1)


@dataclass(frozen=True, slots=True)
class SummaryRuns:
    results: list[FixtureResult]  # the judged first run, one per fixture that worked
    quote_repeats: tuple[Score, ...]  # the gate's aggregate per run; empty if any is free-form
    errors: list[str]  # one per fixture run that failed


def run_summaries(
    summarizer: Summarizer,
    judge: Judge,
    paths: list[Path],
    source: Transcript,
    summaries_dir: Path | None,
    repeats: int,
) -> SummaryRuns:
    """Summarizes every script in `paths` `repeats` times: the first run judged and
    kept in `summaries_dir`, the others scored in code only (no judge call)."""
    if summaries_dir is not None:
        # A fixture that fails this run must not leave the last run's summary behind.
        for old in summaries_dir.glob("*.md"):
            old.unlink()

    scripts_read: list[MeetingScript] = []
    errors: list[str] = []
    for path in paths:
        try:
            scripts_read.append(decode_script(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as e:
            errors.append(f"{path}: {e}")

    results: list[FixtureResult] = []
    for script in scripts_read:
        typer.echo(
            f"STATUS Evaluating {script.id}" + (f" (run 1/{repeats})" if repeats > 1 else "")
        )
        try:
            result = evaluate(script, summarizer, judge, source)
        except (OSError, SummaryError, JudgeError, LLMError) as e:
            errors.append(f"{script.id}: {e}")
            continue
        results.append(result)
        if summaries_dir is not None:
            summaries_dir.mkdir(parents=True, exist_ok=True)
            (summaries_dir / f"{script.id}.md").write_text(result.summary, encoding="utf-8")

    # The gate's metric, once per run: the first from the judged run, the others
    # from summaries scored in code only (no judge call).
    per_repeat: list[list[QuoteResult | None]] = [[r.quotes for r in results]]
    for i in range(2, repeats + 1):
        quotes: list[QuoteResult | None] = []
        for script in scripts_read:
            typer.echo(f"STATUS Evaluating {script.id} (run {i}/{repeats})")
            try:
                quotes.append(evaluate_quotes(script, summarizer, source))
            except (OSError, SummaryError, LLMError) as e:
                errors.append(f"{script.id} (run {i}): {e}")
        per_repeat.append(quotes)
    return SummaryRuns(results, _repeat_scores(per_repeat), errors)


def _repeat_scores(per_repeat: list[list[QuoteResult | None]]) -> tuple[Score, ...]:
    """The aggregate match by quote and owner of each run, or none when any summary
    was free-form (the gate then has nothing to compare)."""
    scores = [aggregate_quote_results(quotes, owned=True) for quotes in per_repeat]
    if any(s is None for s in scores):
        return ()
    return tuple(s for s in scores if s is not None)


def _write(
    out: Path,
    results: list[FixtureResult],
    quote_repeats: tuple[Score, ...],
    transcripts: Path | None,
) -> None:
    judges = {r.judge_model for r in results if r.judge_model}
    summarizers = {r.summary_model for r in results if r.summary_model}
    run = Run(
        created_at=datetime.now(UTC).replace(microsecond=0),
        transcripts="ideal" if transcripts is None else _display(transcripts),
        judge_model=", ".join(sorted(judges)) or None,
        fixtures=tuple(results),
        summary_model=", ".join(sorted(summarizers)) or None,
        quote_repeats=quote_repeats,
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(encode_run(run), encoding="utf-8")
    tmp.replace(out)
    typer.echo(f"\nwrote {out}")


def summarizer(max_attempts: int = MAX_ATTEMPTS) -> Summarizer:
    return LLMSummarizer(ClaudeCLI(), DEFAULT_PROMPT.read_text(encoding="utf-8"), max_attempts)


def _no_notes(source: Transcript) -> Transcript:
    def read(script: MeetingScript) -> tuple[str, str | None]:
        transcript, _ = source(script)
        return transcript, None

    return read


def read_transcripts(folder: Path) -> Transcript:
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


def _previous_repeats(out: Path) -> tuple[Score, ...]:
    if not out.exists():
        return ()
    try:
        return decode_quote_repeats(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()  # `_previous` already said why


def _from_repo(path: Path) -> Path:
    return path if path.is_absolute() else REPO / path


def _display(path: Path) -> str:
    """Repo-relative when inside the repo, so the baseline names no home folder."""
    try:
        return str(path.resolve().relative_to(REPO))
    except ValueError:
        return path.name
