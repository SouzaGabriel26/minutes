"""`minutes eval` with no subcommand: everything measured and gated. It is
the callback of `evals/cli.py`'s app, registered here.

It runs the transcription eval on every rendered fixture, then the summary eval
on the transcripts that run just made and on ideal transcripts (the sources in
`evals/thresholds.toml`), then search and the chat's answers on the question
dataset. It checks every metric of the toml against its baseline and its floor
(`gate.py`), writes a Markdown report and a results file (`eval_report.py`),
prints the report, and exits 1 when a gated metric fails or a step fails. It never
writes a baseline: re-baselining is deliberate, with the parts' `--save`
(`minutes eval transcription`, `summary`, `retrieval` and `answers`).

CI runs no eval (#90): Whisper needs a Mac, and `claude -p` runs
on the owner's subscription, not an API key. `--record` writes the result of a
run with the fingerprint of the code each eval measured (`recorded.py`,
`critical.py`), and CI checks that it matches the code and passed. The meetings'
evals (transcription and summary) are recorded together, since one reads what the other
makes, and so are the chat's (search and answers); either pair can be recorded alone, and
the other keeps the result it had. It also keeps
the transcripts it made in `evals/transcripts/`, which `--no-transcription`
summarizes instead of transcribing: a quicker local loop on summary changes.
"""

import json
import logging
import shutil
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.domain.script import MeetingScript
from minutes.evals import (
    ci_cli,  # noqa: F401  registers `affected` and `check-recorded`
    critical,
    recorded,
    transcription_cli,
)
from minutes.evals.answers_cli import STOPPED, MaxTokens, load_baseline, read_library, run_answers
from minutes.evals.answers_json import AnswersRun
from minutes.evals.baseline_json import decode_aggregate, decode_quote_repeats
from minutes.evals.cli import app, read_transcripts, run_summaries, summarizer
from minutes.evals.eval_report import EvalRun, encode_results, markdown
from minutes.evals.gate import (
    Measurement,
    SummaryScores,
    answer_measurements,
    check_all,
    failed,
    retrieval_measurements,
    summary_measurements,
    transcription_measurements,
)
from minutes.evals.ideal_transcript import ideal_files
from minutes.evals.judge import Judge, LLMJudge
from minutes.evals.retrieval_cli import RetrievalRun, measure_today
from minutes.evals.retrieval_cli import load_baseline as load_retrieval_baseline
from minutes.evals.summary import Run, Transcript, aggregate, aggregate_names
from minutes.evals.thresholds import (
    ANSWERS,
    IDEAL,
    RETRIEVAL,
    SUMMARY,
    TRANSCRIPTION,
    Thresholds,
    decode_thresholds,
)
from minutes.fixtures.cli import DEFAULT_RENDER_DIR, REPO
from minutes.fixtures.render import Variant
from minutes.formats.eval_json import encode_report
from minutes.formats.script_json import decode_script
from minutes.ports.summarizer import Summarizer
from minutes.ports.transcriber import Transcriber
from minutes.rag.cli import stop_on_sigterm

THRESHOLDS = REPO / "evals" / "thresholds.toml"
BASELINES = REPO / "evals" / "baselines"
SCRIPTS = REPO / "fixtures" / "meetings"
# Gitignored, like the parts' last runs: the report, the results file and the summaries.
REPORT_DIR = REPO / "evals" / "runs" / "eval"
REPORT_NAME = "report.md"
RESULTS_NAME = "results.json"
RECORDED = recorded.RECORDED
RECORDED_TRANSCRIPTS = recorded.RECORDED_TRANSCRIPTS
# What a recorded transcript folder keeps: what the summary eval reads.
_TRANSCRIPT_FILES = ("transcript.md", "notes.md")
# What `--record` vouches for, each with its own fingerprint and verdict.
MEETING_EVALS = (TRANSCRIPTION, SUMMARY)
CHAT_EVALS = (RETRIEVAL, ANSWERS)
# Summaries per fixture and source in a recorded run: the quote gate compares their mean.
RECORD_REPEATS = 2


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
    transcription: Annotated[
        bool,
        typer.Option(
            help="Transcribe the rendered fixtures (a Mac). --no-transcription summarizes the "
            "committed transcripts in evals/transcripts/ instead.",
        ),
    ] = True,
    chat: Annotated[
        bool,
        typer.Option(
            help="Run the search and answer evals too: the chat asked the question dataset, "
            "about 860,000 tokens of claude -p a round."
        ),
    ] = True,
    answer_rounds: Annotated[
        int, typer.Option(min=1, help="Times the chat is asked every question.")
    ] = 1,
    max_tokens: MaxTokens = None,
    record: Annotated[
        bool,
        typer.Option(
            help="Write evals/results/latest.json and evals/transcripts/ for CI to check; "
            "commit them. Needs the critical files committed. With --no-chat, or with "
            "--no-transcription --no-summary, the evals left out keep their recorded result.",
        ),
    ] = False,
) -> None:
    """Run the transcription, summary, search and answer evals, gate them on
    evals/thresholds.toml and write a report. Exits 1 below the thresholds.

    Its options go before a subcommand's name; `minutes eval transcription`,
    `summary`, `retrieval` and `answers` run one part alone."""
    if ctx.invoked_subcommand is not None:
        return
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    rendered, thresholds, report_dir = (_from_repo(p) for p in (rendered, thresholds, report_dir))
    try:
        gates = decode_thresholds(thresholds.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        typer.echo(f"{thresholds}: {e}", err=True)
        raise typer.Exit(1) from e
    if not (transcription or summary or chat):
        raise typer.BadParameter("nothing to run")
    if record and transcription != summary:
        raise typer.BadParameter(
            "--record records the transcription and the summary together: run both or neither"
        )
    if record and summary and repeats < RECORD_REPEATS:
        # One summary per fixture is too noisy to vouch for the quote gate.
        raise typer.BadParameter(f"--record needs --repeats {RECORD_REPEATS} or more")
    if record and (
        # The module's values at call time, not the options' defaults.
        rendered != _from_repo(DEFAULT_RENDER_DIR)
        or thresholds != _from_repo(THRESHOLDS)
        or report_dir != _from_repo(REPORT_DIR)
    ):
        # The fingerprint covers the committed thresholds and fixtures, not other ones.
        raise typer.BadParameter(
            "--record runs with the default --rendered, --thresholds and --report-dir"
        )
    if record:
        # Checked first: an hour of transcription must not end in a result that
        # cannot be recorded.
        names = (MEETING_EVALS if summary else ()) + (CHAT_EVALS if chat else ())
        if len(names) < len(critical.CRITICAL):
            _require_recorded()
        _require_committed(names)
        if summary:
            _require_rendered_as_committed(rendered)
        measured = _fingerprints(names)
    if chat:
        stop_on_sigterm()  # so that the embedding model's server does not outlive the run
    steps = (summarizer(), LLMJudge(ClaudeCLI(model=judge_model))) if summary else None
    run = run_all(
        transcription_cli._transcriber([]) if transcription else None,
        steps,
        gates,
        rendered,
        runs,
        report_dir,
        BASELINES,
        SCRIPTS,
        repeats=repeats,
        transcripts=None if transcription else RECORDED_TRANSCRIPTS,
        chat=ChatOptions(answer_rounds, judge_model, max_tokens) if chat else None,
    )
    if record:
        _record(
            run,
            measured,
            report_dir,
            rendered / transcription_cli.WORK_SUBDIR,
            gates.summary_sources,
        )
    if not run.passed:
        raise typer.Exit(1)


@dataclass(frozen=True, slots=True)
class ChatOptions:
    rounds: int = 1
    judge_model: str | None = None
    max_tokens: int | None = None


def run_all(
    transcriber: Transcriber | None,
    summary: tuple[Summarizer, Judge] | None,
    gates: Thresholds,
    rendered: Path,
    runs: int,
    report_dir: Path,
    baselines: Path,
    scripts: Path,
    *,
    repeats: int = 1,
    transcripts: Path | None = None,
    chat: ChatOptions | None = None,
) -> EvalRun:
    """Runs the evals, writes the report and the results file to `report_dir`,
    prints the report and returns the run. Exits 1 (typer.Exit) when the
    transcription eval cannot run at all.

    With no `transcriber`, nothing is transcribed and the summary reads its
    non-ideal sources from `transcripts/<source>/` (the recorded ones)."""
    created_at = datetime.now(UTC).replace(microsecond=0)
    work = rendered / transcription_cli.WORK_SUBDIR
    report = None
    measured: dict[str, Measurement] = {}
    ran: set[str] = set()
    if transcriber is not None:
        fixtures = transcription_cli.rendered_fixtures(rendered, None, list(Variant))
        report = transcription_cli.run_eval(
            transcriber, transcription_cli.TRANSCRIBER_NAME, fixtures, work, runs
        )
        last = work / transcription_cli.LAST_RUN_NAME
        last.write_text(encode_report(report), encoding="utf-8")
        reference = transcription_cli.load_report(baselines / "transcription.json")
        same = reference is not None and transcription_cli.same_machine(
            reference.environment, report.environment
        )
        measured = transcription_measurements(report, reference, same)
        ran.add(TRANSCRIPTION)
    source_dir = work if transcriber is not None else (transcripts or work)
    source_label = "fixtures/rendered/eval" if transcriber is not None else "evals/transcripts"

    summaries: dict[str, Run] = {}
    errors: list[str] = []
    if summary is not None:
        paths = sorted(scripts.glob("*/script.json"))
        for source in gates.summary_sources:
            typer.echo(f"STATUS Summarizing on {source} transcripts")
            if source == IDEAL:
                read: Transcript = ideal_files
            elif (source_dir / source).is_dir():
                read = read_transcripts(source_dir / source)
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
                transcripts=IDEAL if source == IDEAL else f"{source_label}/{source}",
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

    searched, answered, chat_errors = _run_chat(chat, measured) if chat else (None, None, [])
    ran |= {name for name, r in ((RETRIEVAL, searched), (ANSWERS, answered)) if r is not None}

    run = EvalRun(
        created_at=created_at,
        rows=tuple(check_all(gates.metrics, measured, ran)),
        transcription=report,
        case_measurements=_cases(measured),
        summaries=summaries,
        errors=tuple(errors),
        retrieval=searched,
        answers=answered,
        chat_errors=tuple(chat_errors),
    )
    text = markdown(run)
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / REPORT_NAME).write_text(text, encoding="utf-8")
    (report_dir / RESULTS_NAME).write_text(encode_results(run), encoding="utf-8")
    typer.echo("")
    typer.echo(text)
    typer.echo(f"wrote {report_dir / REPORT_NAME} and {RESULTS_NAME}")
    return run


def _run_chat(
    options: ChatOptions, measured: dict[str, Measurement]
) -> tuple[RetrievalRun | None, AnswersRun | None, list[str]]:
    """Search first: it is free, and says early that the embedding model is missing. What
    was measured goes into `measured`; the errors say what could not be."""
    searched = answered = None
    errors: list[str] = []
    try:
        library = read_library()
        searched = measure_today(library)
        before = load_retrieval_baseline()
        measured |= retrieval_measurements(searched.results, before)
    except STOPPED as e:
        return searched, None, [f"search: {e}"]
    try:
        # Read first: it must not be what fails after the tokens are spent.
        answers_before = load_baseline(library)
    except (OSError, ValueError) as e:
        typer.echo(f"ignoring the baseline of the answers: {e}", err=True)
        answers_before = None
    try:
        answered = run_answers(
            library,
            options.rounds,
            judge_model=options.judge_model,
            max_tokens=options.max_tokens,
        )
        measured |= answer_measurements(answered, answers_before)
    except STOPPED as e:
        errors.append(f"answers: {e}")
    return searched, answered, errors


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


def _display(path: Path) -> str:
    """Repo-relative when inside the repo, so a results file names no home folder."""
    try:
        return str(path.resolve().relative_to(REPO.resolve()))
    except ValueError:
        return path.name


def _require_recorded() -> None:
    """A partial run is added to the recorded one, so that has to be readable."""
    if not RECORDED.exists():
        return
    try:
        recorded.decode_recorded(RECORDED.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        typer.echo(f"cannot add to {_display(RECORDED)}: {e}", err=True)
        raise typer.Exit(1) from e


def _require_committed(names: Sequence[str]) -> None:
    try:
        dirty = sorted({p for name in names for p in critical.uncommitted(REPO, name)})
    except critical.GitError as e:
        typer.echo(f"cannot check git: {e}", err=True)
        raise typer.Exit(1) from e
    if dirty:
        typer.echo(
            "--record measures committed code only; commit or stash these first:\n  "
            + "\n  ".join(dirty),
            err=True,
        )
        raise typer.Exit(1)


def rendering_problems(scripts: Path, rendered: Path) -> list[str]:
    """Why the renderings are not the committed scripts: every case of `scripts`,
    in every variant, rendered from the same script (turn times aside, which
    rendering adds), and nothing else. A recorded run vouches for the committed
    fixtures, so it must have measured exactly them."""
    problems = []
    wanted = {p.parent.name: p for p in scripts.glob("*/script.json")}
    for variant in Variant:
        found = {
            p.parent.name
            for p in (rendered / variant).glob("*/script.json")
            if not p.parent.name.startswith(".")
        }
        problems += [f"{variant}/{c}: not rendered" for c in sorted(set(wanted) - found)]
        problems += [f"{variant}/{c}: no such fixture" for c in sorted(found - set(wanted))]
        for case in sorted(set(wanted) & found):
            try:
                committed = decode_script(wanted[case].read_text(encoding="utf-8"))
                made = decode_script((rendered / variant / case / "script.json").read_text("utf-8"))
            except (OSError, ValueError) as e:
                problems.append(f"{variant}/{case}: {e}")
                continue
            if _untimed(made) != _untimed(committed):
                problems.append(f"{variant}/{case}: rendered from an older script.json")
    return problems


def _untimed(script: MeetingScript) -> MeetingScript:
    turns = tuple(replace(t, start_ms=None, end_ms=None) for t in script.turns)
    return replace(script, turns=turns)


def _require_rendered_as_committed(rendered: Path) -> None:
    problems = rendering_problems(SCRIPTS, rendered)
    if problems:
        typer.echo(
            "--record measures every committed fixture as it is; render them first "
            "(`minutes fixtures render`):\n  " + "\n  ".join(problems),
            err=True,
        )
        raise typer.Exit(1)


def transcription_passed(run: EvalRun) -> bool:
    """The transcription eval's verdict: its rows. A summary failure is the summary's."""
    return run.transcription is not None and not any(
        r.threshold.eval == TRANSCRIPTION for r in failed(run.rows)
    )


def summary_passed(run: EvalRun) -> bool:
    """The summary eval's verdict: its rows, and every fixture summarized (the only
    errors a run collects are the summary's)."""
    return (
        bool(run.summaries)
        and not run.errors
        and not any(r.threshold.eval == SUMMARY for r in failed(run.rows))
    )


def chat_passed(run: EvalRun, name: str) -> bool:
    """The verdict of search or of the answers: measured whole, and its rows."""
    measured = run.retrieval if name == RETRIEVAL else run.answers
    return measured is not None and not any(r.threshold.eval == name for r in failed(run.rows))


def _fingerprints(names: Sequence[str]) -> dict[str, str]:
    try:
        return {name: critical.fingerprint(REPO, name) for name in names}
    except (critical.GitError, OSError) as e:
        typer.echo(f"cannot fingerprint the code: {e}", err=True)
        raise typer.Exit(1) from e


def _passed(run: EvalRun, name: str) -> bool:
    if name == TRANSCRIPTION:
        return transcription_passed(run)
    return summary_passed(run) if name == SUMMARY else chat_passed(run, name)


def _recorded_before() -> recorded.RecordedJson | None:
    if not RECORDED.exists():
        return None
    try:
        return recorded.decode_recorded(RECORDED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # a full run replaces it; `_require_recorded` checked a partial one


def _record(
    run: EvalRun,
    measured: dict[str, str],
    report_dir: Path,
    work: Path,
    sources: tuple[str, ...],
) -> None:
    """Writes the recorded result and copies the transcripts this run made.
    `measured`: the fingerprints taken before the run, which must still hold."""
    if _fingerprints(tuple(measured)) != measured:
        typer.echo(
            "cannot record: the critical files changed while the eval ran (an edit or "
            "another branch checked out). Run it again.",
            err=True,
        )
        raise typer.Exit(1)
    try:
        commit = critical.head(REPO)
    except critical.GitError as e:
        typer.echo(f"cannot record: {e}", err=True)
        raise typer.Exit(1) from e
    # The results file is committed to a public repository: no home folder in it.
    text = (report_dir / RESULTS_NAME).read_text(encoding="utf-8")
    results = json.loads(text.replace(f"{REPO.resolve()}/", "").replace(f"{REPO}/", ""))
    cases = {p.parent.name for p in SCRIPTS.glob("*/script.json")}
    for source in sources if SUMMARY in measured else ():
        if source == IDEAL or not (work / source).is_dir():
            continue
        target = RECORDED_TRANSCRIPTS / source
        if target.exists():
            shutil.rmtree(target)  # a fixture removed since must not linger
        for case in sorted(p for p in (work / source).iterdir() if p.name in cases):
            for name in _TRANSCRIPT_FILES:
                if (case / name).exists():
                    (target / case.name).mkdir(parents=True, exist_ok=True)
                    shutil.copy2(case / name, target / case.name / name)
    RECORDED.parent.mkdir(parents=True, exist_ok=True)
    verdicts = {name: _passed(run, name) for name in measured}
    text = recorded.encode_recorded(
        run.created_at, commit, measured, verdicts, results, before=_recorded_before()
    )
    tmp = RECORDED.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(RECORDED)
    failing = [name for name, ok in verdicts.items() if not ok]
    verdict = (
        f"did NOT pass {' and '.join(failing)} (CI will block the release)" if failing else "passed"
    )
    transcripts = f" and {_display(RECORDED_TRANSCRIPTS)}/" if SUMMARY in measured else ""
    typer.echo(
        f"recorded {_display(RECORDED)}{transcripts}: the run {verdict}. Commit what it wrote."
    )
