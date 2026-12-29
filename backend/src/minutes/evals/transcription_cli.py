"""`minutes eval transcription`: `minutes transcribe`'s pipeline measured on the
rendered fixtures. Registered on the `minutes eval` app by `evals/cli.py`.

It transcribes every rendered fixture several times,
prints its numbers next to a reference run, and writes the run to
fixtures/rendered/eval/transcription-last.json. With `--save` the run becomes
the committed baseline, evals/baselines/transcription.json, even when it is worse:
re-baselining after a deliberate change is what `--save` is for.
"""

import os
import platform
import subprocess
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.speexdsp import load_speexdsp
from minutes.adapters.whisper_cpp import WhisperCpp
from minutes.domain.evaluation import EvalReport
from minutes.evals.attribution import ERROR_CAUSES
from minutes.evals.ported_pipeline import PortedPipeline
from minutes.evals.transcription import (
    AttendeeList,
    Change,
    FixtureError,
    FixtureScore,
    compare,
    run_fixture,
    summarize,
)
from minutes.fixtures.cli import DEFAULT_RENDER_DIR, REPO
from minutes.fixtures.render import Variant
from minutes.formats.eval_json import decode_report, encode_report
from minutes.ports.transcriber import Transcriber, TranscriptionError

BASELINE = REPO / "evals" / "baselines" / "transcription.json"
# Under --rendered (fixtures/rendered/, gitignored): copies of the audio, the
# transcripts of the last run (kept to inspect), and the last run's numbers.
WORK_SUBDIR = "eval"
LAST_RUN_NAME = "transcription-last.json"
# Three runs show whether the output moves at all, at three times the cost of one.
DEFAULT_RUNS = 3
# Shown in the comparison table: one rate per question the eval answers.
SHOWN = ("wer", "speaker_accuracy", "word_speaker_accuracy", "realtime_factor")


# The name written into the run's `transcriber` field. Baselines saved before the
# app switched (#21) say "scripts/transcribe.sh", which the port matched exactly.
TRANSCRIBER_NAME = "minutes transcribe"


class Stage(StrEnum):
    """A step `--without` turns off, to measure what it is worth (ablation)."""

    ECHO = "echo"  # speexdsp echo removal on the mic: it matters on the speakers variant
    VAD = "vad"  # Silero VAD: Whisper hears fixed 28 s windows of the whole file instead
    VOICES = "voices"  # voice separation: the other side stays a single "Them"
    VOICE_CHECK = "voice-check"  # the second look at the voice of each line


def transcription(
    cases: Annotated[
        list[str] | None, typer.Argument(help="Case ids. Default: every rendered case.")
    ] = None,
    rendered: Annotated[
        Path,
        typer.Option(help="Folder of `minutes fixtures render`.", show_default="fixtures/rendered"),
    ] = DEFAULT_RENDER_DIR,
    variants: Annotated[
        list[Variant] | None,
        typer.Option("--variant", help="headset or speakers. Default: both."),
    ] = None,
    runs: Annotated[int, typer.Option(min=1, help="Times each fixture is transcribed.")] = (
        DEFAULT_RUNS
    ),
    against: Annotated[
        Path,
        typer.Option(
            help="Run to compare with, e.g. fixtures/rendered/eval/transcription-last.json.",
            show_default="evals/baselines/transcription.json",
        ),
    ] = BASELINE,
    save: Annotated[
        bool, typer.Option(help="Write this run as evals/baselines/transcription.json.")
    ] = False,
    without: Annotated[
        list[Stage] | None,
        typer.Option(
            "--without",
            help="Turn a step off to measure what it is worth (repeatable). Reported, not gated.",
        ),
    ] = None,
    attendees: Annotated[
        AttendeeList,
        typer.Option(help="How right the attendee list is. Reported, not gated, unless exact."),
    ] = AttendeeList.EXACT,
) -> None:
    """Transcribe every rendered fixture with `minutes transcribe`'s pipeline and score it."""
    if save and (cases or variants):
        # The baseline is the whole dataset; a subset would drop the other fixtures.
        raise typer.BadParameter("--save needs every case and variant; drop the filters")
    ablated = sorted(set(without or []))
    if save and ablated:
        raise typer.BadParameter("--save records the full pipeline; drop --without")
    if save and attendees != AttendeeList.EXACT:
        raise typer.BadParameter("--save records the right attendee lists; drop --attendees")
    # What makes this run another measurement than the baseline's, if anything.
    changes = [f"without {', '.join(ablated)}"] if ablated else []
    if attendees != AttendeeList.EXACT:
        changes.append(f"attendees {attendees}")
    # Relative paths are read from the repository root, since `uv run --directory
    # backend` runs the command from backend/.
    rendered, against = _from_repo(rendered), _from_repo(against)
    reference = load_report(against)  # before the run: --against may be the last-run file
    work = rendered / WORK_SUBDIR
    report = run_eval(
        _transcriber(ablated),
        " ".join([TRANSCRIBER_NAME, *changes]),
        rendered_fixtures(rendered, cases, variants or list(Variant)),
        work,
        runs,
        attendees,
    )
    # Such a run keeps its own file, so it never replaces the full pipeline's last run.
    suffix = "-".join(change.replace(", ", "-").replace(" ", "-") for change in changes)
    last = work / (f"transcription-{suffix}.json" if changes else LAST_RUN_NAME)
    last.parent.mkdir(parents=True, exist_ok=True)
    last.write_text(encode_report(report), encoding="utf-8")
    worse = print_report(report, reference, against)
    if save:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        tmp = BASELINE.with_suffix(".json.tmp")
        tmp.write_text(encode_report(report), encoding="utf-8")
        tmp.replace(BASELINE)  # atomic: an interrupted save never truncates the baseline
        typer.echo(f"wrote {BASELINE}")
    if changes:
        typer.echo(
            f"note: the transcripts in {work} are now this run's; run without "
            "--without and --attendees before `minutes eval summary --transcripts` reads them",
            err=True,
        )
    if worse and not changes:
        # A regression gate. Without a step, or with a wrong attendee list, the run is
        # expected to differ: the table is the result, not a failure.
        raise typer.Exit(1)


def run_eval(
    transcriber: Transcriber,
    name: str,
    fixtures: list[tuple[str, Path]],
    work: Path,
    runs: int,
    attendees: AttendeeList = AttendeeList.EXACT,
) -> EvalReport:
    """Runs are the outer loop, so a slowdown of the machine (heat, another job)
    spreads over every fixture instead of landing on one."""
    per_run: list[dict[str, FixtureScore]] = []
    for i in range(1, runs + 1):
        scores: dict[str, FixtureScore] = {}
        for key, source in fixtures:
            typer.echo(f"STATUS Transcribing {key} (run {i}/{runs})")
            try:
                scores[key] = run_fixture(transcriber, source, work / key, attendees=attendees)
            except (FixtureError, TranscriptionError, OSError, ValueError) as e:
                typer.echo(f"{key}: {e}", err=True)
                raise typer.Exit(1) from e
            m = scores[key].metrics()
            typer.echo(
                f"{key}: WER {m['wer']:.1%}, speakers {m['speaker_accuracy']:.0%}, "
                f"{m['seconds']:.0f} s"
            )
        per_run.append(scores)
    return EvalReport(date.today(), name, machine_environment(), summarize(per_run))


VOICE_TROUBLE = (
    "Voice check stopped",
    "Voice check failed",
    "no voice check",
    "no voice for the line",
    "Voice separation stopped",
    "diarization failed",
    "unreadable",
)


# How the voices were fitted to the attendee list (`voices/linking.py`).
VOICE_FIT = ("More voices than attendees", "Kept ")


def _voice_lines(line: str) -> None:
    """A run whose voice separation stopped or skipped files scores its lines as a
    single "Them", or keeps the diarizer's labels when the voice check did: said next to
    that run, so its numbers are not taken at face value. What linking did to fit the
    attendee list is said too: its limits are judged by these lines."""
    if any(t in line for t in VOICE_TROUBLE):
        typer.echo(f"  warning: {line}", err=True)
    elif line.startswith(VOICE_FIT):
        typer.echo(f"  {line}", err=True)


def _transcriber(without: list[Stage]) -> Transcriber:
    return PortedPipeline(
        WhisperCpp(vad=Stage.VAD not in without),
        canceller=(lambda: None) if Stage.ECHO in without else load_speexdsp,
        log=_voice_lines,
        separate_voices=Stage.VOICES not in without,
        check_voices=Stage.VOICE_CHECK not in without,
    )


def rendered_fixtures(
    rendered: Path, cases: list[str] | None, variants: list[Variant]
) -> list[tuple[str, Path]]:
    found = []
    for variant in variants:
        if cases:
            folders = [rendered / variant / c for c in cases]
        else:
            # Dot folders are renderings still being written.
            folders = sorted(
                p.parent
                for p in (rendered / variant).glob("*/script.json")
                if not p.parent.name.startswith(".")
            )
        found += [(f"{variant}/{f.name}", f) for f in folders]
    missing = [str(f) for _, f in found if not (f / "script.json").exists()]
    if missing or not found:
        typer.echo(
            f"not rendered: {', '.join(missing) or rendered}; run `minutes fixtures render`",
            err=True,
        )
        raise typer.Exit(1)
    return found


def load_report(path: Path) -> EvalReport | None:
    if not path.exists():
        return None
    try:
        return decode_report(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        typer.echo(f"ignoring {path}: {e}", err=True)
        return None


def print_report(
    report: EvalReport, reference: EvalReport | None, against: Path, *, gate_time: bool = True
) -> bool:
    """Prints the table; True when some metric got worse beyond tolerance. Time
    counts only on the reference's machine, and only with `gate_time`."""
    changes: dict[tuple[str, str], Change] = {}
    if reference is not None:
        changes = {(c.key, c.metric): c for c in compare(report.results, reference.results)}
        typer.echo(f"\nCompared with {against.name} ({reference.date}); * = beyond tolerance")
        if not same_machine(reference.environment, report.environment):
            # Time depends on the machine and the model; rates mostly on the model.
            typer.echo(
                f"warning: measured on {_describe(reference.environment)}, "
                f"now on {_describe(report.environment)}; times are not compared"
            )
    else:
        typer.echo(f"\nNo reference at {against}")
    typer.echo(f"{'':28}" + "".join(f"{m:>28}" for m in SHOWN))
    for key, summary in report.results.items():
        cells = []
        for metric in SHOWN:
            value = summary.mean[metric]
            cell = _fmt(metric, value) + f" ±{_fmt(metric, summary.spread[metric] / 2)}"
            if c := changes.get((key, metric)):
                mark = "*" if c.verdict != "same" else " "
                cell += f" ({_signed(metric, c.delta)}{mark})"
            cells.append(f"{cell:>28}")
        typer.echo(f"{key:28}" + "".join(cells))
    _print_causes(report)
    worse = [c for c in changes.values() if c.verdict == "worse"]
    different = reference is not None and not same_machine(
        reference.environment, report.environment
    )
    if different or not gate_time:
        worse = [c for c in worse if c.metric not in TIME_METRICS]
    if worse:
        typer.echo("\nWorse than the reference beyond its run-to-run variance:")
        for c in worse:
            typer.echo(
                f"  {c.key} {c.metric}: {_fmt(c.metric, c.reference)} -> "
                f"{_fmt(c.metric, c.current)} (tolerance {_fmt(c.metric, c.tolerance)})"
            )
    return bool(worse)


def _print_causes(report: EvalReport) -> None:
    """Wrong turns by cause, as shares of all turns: what a speaker change should
    attack. Baselines saved before the breakdown existed have no such metrics."""
    keys = [k for k, s in report.results.items() if all(c in s.mean for c in ERROR_CAUSES)]
    if not keys:
        return
    typer.echo("\nWrong turns by cause (share of all turns)")
    typer.echo(f"{'':28}" + "".join(f"{c:>15}" for c in ERROR_CAUSES))
    for key in keys:
        mean = report.results[key].mean
        typer.echo(f"{key:28}" + "".join(f"{mean[c]:>15.1%}" for c in ERROR_CAUSES))


# Compared only on the same hardware and model; an OS update does not count.
TIME_METRICS = ("seconds", "realtime_factor")
_MACHINE_KEYS = ("machine", "chip", "whisper_model")


def same_machine(a: dict[str, str], b: dict[str, str]) -> bool:
    return all(a.get(k) == b.get(k) for k in _MACHINE_KEYS)


def _from_repo(path: Path) -> Path:
    return path if path.is_absolute() else REPO / path


def _describe(environment: dict[str, str]) -> str:
    return ", ".join(environment.values()) or "an unknown machine"


def _fmt(metric: str, value: float) -> str:
    return f"{value:.2f}" if metric in ("seconds", "realtime_factor") else f"{value:.1%}"


def _signed(metric: str, value: float) -> str:
    return ("+" if value >= 0 else "") + _fmt(metric, value)


def machine_environment() -> dict[str, str]:
    """What the numbers depend on besides the code. Hardware only, nothing about
    the person: the file is committed to a public repository."""
    env = {
        "machine": platform.machine(),
        "os": f"macOS {platform.mac_ver()[0]}" if platform.mac_ver()[0] else platform.system(),
        # WhisperCpp's own default when the variable is unset.
        "whisper_model": Path(
            os.environ.get("MINUTES_WHISPER_MODEL", "ggml-large-v3-turbo-q5_0.bin")
        ).name,
    }
    try:
        chip = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        chip = ""
    if chip:
        env["chip"] = chip
    return env
