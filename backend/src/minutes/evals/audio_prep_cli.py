"""`minutes eval audio-prep`: the ported audio preparation next to today's scripts
on the rendered fixtures. Registered on the `minutes eval` app by `evals/cli.py`.

Each fixture is copied twice under fixtures/rendered/eval-audio-prep/; one copy
goes through `scripts/repair_wav.py` and `scripts/aec.py` on the Python the app
uses, the other through `minutes.audio_prep`. Exits 1 when any chunk differs
(see `evals/audio_prep.py`). macOS only in practice: both sides need speexdsp."""

import shutil
import subprocess
import time
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.speexdsp import load_speexdsp
from minutes.audio_prep.stage import prepare_audio
from minutes.evals.audio_prep import MAX_SAMPLE_DIFF, ChunkComparison, compare_folders
from minutes.evals.transcription_cli import rendered_fixtures
from minutes.fixtures.cli import DEFAULT_RENDER_DIR, REPO
from minutes.fixtures.render import Variant

WORK_SUBDIR = "eval-audio-prep"
SYSTEM_PYTHON = Path("/usr/bin/python3")  # what transcribe.sh runs the scripts with


def audio_prep(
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
    scripts: Annotated[
        Path, typer.Option(help="Folder with repair_wav.py and aec.py.", show_default="scripts")
    ] = REPO / "scripts",
    python: Annotated[
        Path, typer.Option(help="Python that runs the scripts (needs audioop: 3.12 or older).")
    ] = SYSTEM_PYTHON,
) -> None:
    """Prepare every rendered fixture's audio with the scripts and with the port,
    and check that both take the same decisions and write the same audio."""
    rendered, scripts = _from_repo(rendered), _from_repo(scripts)
    fixtures = rendered_fixtures(rendered, cases, variants or list(Variant))
    canceller = load_speexdsp()
    if canceller is None:
        typer.echo("speexdsp not installed (run setup.sh)", err=True)
        raise typer.Exit(1)

    mismatches = 0
    for key, source in fixtures:
        typer.echo(f"STATUS Preparing {key}")
        work = rendered / WORK_SUBDIR / key
        script_copy, port_copy = (
            _fresh_copy(source, work / "script"),
            _fresh_copy(source, work / "port"),
        )
        started = time.monotonic()
        for name in ("repair_wav.py", "aec.py"):
            result = subprocess.run(
                [str(python), "-I", str(scripts / name), str(script_copy.resolve())],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                typer.echo(f"{key}: {name} exited {result.returncode}: {result.stderr}", err=True)
                raise typer.Exit(1)
        script_s = time.monotonic() - started

        started = time.monotonic()
        prepare_audio(
            LocalFolderRepository(port_copy.parent), port_copy.name, canceller, lambda _: None
        )
        port_s = time.monotonic() - started

        rows = compare_folders(script_copy, port_copy)
        bad = [r for r in rows if not r.matches]
        mismatches += len(bad)
        removed = sum(1 for r in rows if r.port_removed)
        typer.echo(
            f"{key}: {len(rows) - len(bad)}/{len(rows)} files match, echo removed from "
            f"{removed}; scripts {script_s:.1f} s, port {port_s:.1f} s"
        )
        for row in bad:
            typer.echo(f"  {_describe(row)}")
    if mismatches:
        typer.echo(f"{mismatches} file(s) differ (tolerance {MAX_SAMPLE_DIFF} step per sample)")
        raise typer.Exit(1)
    typer.echo("The port matches the scripts on every fixture.")


def _fresh_copy(source: Path, target: Path) -> Path:
    """`target` replaced by a copy of the fixture's meta.json and audio/ (the scripts
    never touch the rest), so the rendering itself is never written to."""
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    shutil.copy2(source / "meta.json", target / "meta.json")
    shutil.copytree(source / "audio", target / "audio")
    return target


def _describe(row: ChunkComparison) -> str:
    def decision(removed: bool | None) -> str:
        return "missing" if removed is None else "echo removed" if removed else "kept"

    diff = "unreadable or other length" if row.max_diff is None else f"max diff {row.max_diff}"
    return (
        f"{row.name}: scripts {decision(row.script_removed)}, "
        f"port {decision(row.port_removed)}, {diff}"
    )


def _from_repo(path: Path) -> Path:
    # `uv run --directory backend` runs from backend/; relative paths mean the repo root.
    return path if path.is_absolute() else REPO / path
