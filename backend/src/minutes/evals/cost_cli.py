"""`minutes eval cost <case>`: the time and the peak memory of a transcription job (#190).

It runs `minutes transcribe` on a fresh copy of a rendered fixture, as the app does, and
prints how long it took and the most memory all its processes held at once, the GPU's
included. Reported, not gated. The numbers depend on the Mac and on what else runs on it,
so nothing else heavy may run meanwhile.
"""

import sys
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters import macos_footprint
from minutes.evals.job_cost import JobCost, MeasuredJob
from minutes.evals.transcription import FixtureError, FixtureScore, run_fixture
from minutes.fixtures.cli import DEFAULT_RENDER_DIR, REPO
from minutes.fixtures.render import Variant
from minutes.ports.transcriber import TranscriptionError

# Under --rendered (gitignored), apart from the other evals' work folders.
WORK_SUBDIR = "cost"
GB = 1e9  # as Activity Monitor counts, and the limit of #190


def cost(
    case: Annotated[str, typer.Argument(help="A rendered fixture's id.")] = "long-pt",
    variant: Annotated[Variant, typer.Option(help="headset or speakers.")] = Variant.HEADSET,
    rendered: Annotated[
        Path,
        typer.Option(help="Folder of `minutes fixtures render`.", show_default="fixtures/rendered"),
    ] = DEFAULT_RENDER_DIR,
    runs: Annotated[int, typer.Option(min=1, help="Times the job runs.")] = 1,
) -> None:
    """Measure the time and the peak memory, GPU included, of a transcription job."""
    if not macos_footprint.supported():
        typer.echo("the memory of a job can only be measured on macOS", err=True)
        raise typer.Exit(1)
    rendered = rendered if rendered.is_absolute() else REPO / rendered
    # The `minutes` of the environment this runs in, as the app starts it.
    minutes = Path(sys.executable).parent / "minutes"
    job = MeasuredJob([str(minutes), "transcribe"], macos_footprint.group_memory)
    for i in range(1, runs + 1):
        typer.echo(f"STATUS Transcribing {variant}/{case} ({i}/{runs})")
        try:
            score = run_fixture(
                job, rendered / variant / case, rendered / WORK_SUBDIR / variant / case
            )
        except (FixtureError, TranscriptionError, OSError, ValueError) as e:
            typer.echo(f"{variant}/{case}: {e}", err=True)
            raise typer.Exit(1) from e
        if job.last is not None:
            for line in cost_lines(job.last, score):
                typer.echo(line)


def cost_lines(measured: JobCost, score: FixtureScore) -> list[str]:
    lines = [
        f"time       {measured.seconds:.1f} s "
        f"({measured.seconds / score.audio_seconds:.3f} of the audio)",
        f"peak       {measured.peak / GB:.2f} GB, GPU included, at {measured.peak_at:.1f} s",
        *(
            f"           {p.footprint / GB:.2f} GB {p.name}"
            for p in measured.at_peak
            if p.footprint >= GB / 100
        ),
        f"           {measured.samples} readings, at most {measured.longest_gap:.2f} s apart",
        f"largest    {measured.largest_process / GB:.2f} GB in one process, "
        "by the system's own count",
        f"neural     {measured.neural_peak / GB:.2f} GB for the Neural Engine, not in the peak",
        f"words      {score.both.wer:.1%} wrong",
    ]
    if measured.largest_process > measured.peak:
        lines.append("WARNING: the readings missed the peak: one process alone held more")
    return lines
