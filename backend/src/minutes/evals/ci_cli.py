"""`minutes eval affected`, `check-recorded` and `history`: what CI runs to gate a
pull request without a Mac (#90), and the recorded runs over time (#92).
Registered on the `minutes eval` app.

- `affected --base <ref>` prints, per eval, whether the files changed since
  `<ref>` can move its numbers (`critical.py`), as `name=true|false` lines that
  GitHub Actions reads from `$GITHUB_OUTPUT`.
- `check-recorded --eval <name>` exits 1 unless `evals/results/latest.json` holds
  a passing run of that eval on its critical files as they are now, and says how
  to record one. CI runs no eval itself: it checks the recorded run.
"""

from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from minutes.evals import critical, history
from minutes.evals.cli import app
from minutes.evals.recorded import RECORDED, RecordedJson, decode_recorded, problems
from minutes.fixtures.cli import REPO

# The models the summary baselines were saved with (README, "The gate in CI").
RECORD_COMMAND = (
    "ANTHROPIC_MODEL=claude-opus-5-5 uv run --directory backend minutes eval --record "
    "--repeats 2 --judge-model claude-opus-5-5"
)
# Added to it, the evals of the other pair keep the result they have.
ONLY = {
    critical.TRANSCRIPTION: "--no-chat",
    critical.SUMMARY: "--no-chat",
    critical.RETRIEVAL: "--no-transcription --no-summary",
    critical.ANSWERS: "--no-transcription --no-summary",
}


class Recorded(StrEnum):
    """An eval `--record` vouches for."""

    TRANSCRIPTION = critical.TRANSCRIPTION
    SUMMARY = critical.SUMMARY
    RETRIEVAL = critical.RETRIEVAL
    ANSWERS = critical.ANSWERS


@app.command()
def affected(
    base: Annotated[str, typer.Option(help="Git ref to compare HEAD with, e.g. origin/main.")],
) -> None:
    """Print which evals the changes since BASE can move (name=true|false)."""
    try:
        changed = critical.changed_since(REPO, base)
    except critical.GitError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    for name, hit in critical.affected(changed).items():
        typer.echo(f"{name}={'true' if hit else 'false'}")


@app.command(name="check-recorded")
def check_recorded(
    eval_name: Annotated[
        Recorded, typer.Option("--eval", help="The eval whose recorded run to check.")
    ],
    recorded: Annotated[
        Path | None,
        typer.Option(help="Recorded result.", show_default="evals/results/latest.json"),
    ] = None,
) -> None:
    """Exit 1 unless the recorded run of the eval passed on the code as it is now."""
    recorded = recorded or RECORDED
    name = eval_name.value
    try:
        fingerprint = critical.fingerprint(REPO, name)
    except (critical.GitError, OSError) as e:
        typer.echo(f"cannot fingerprint the code: {e}", err=True)
        raise typer.Exit(1) from e
    found = problems(_load(recorded), name, fingerprint)
    if found:
        typer.echo(f"The {name} eval has no passing recorded run for this code:", err=True)
        for problem in found:
            typer.echo(f"  - {problem}", err=True)
        typer.echo(
            f"On a Mac, on this branch with its changes committed, run\n"
            f"  {RECORD_COMMAND} {ONLY[name]}\n"
            "and commit evals/results/latest.json and evals/transcripts/.",
            err=True,
        )
        raise typer.Exit(1)
    typer.echo(f"The recorded {name} run matches this code ({fingerprint[:12]}) and passed.")


def _load(path: Path) -> RecordedJson | None:
    if not path.exists():
        return None
    try:
        return decode_recorded(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        typer.echo(f"cannot read {path}: {e}", err=True)
        return None


@app.command(name="history")
def history_cmd(
    last: Annotated[int, typer.Option(min=1, help="How many recorded runs to show.")] = 6,
) -> None:
    """Show the gated metrics of the last recorded runs (the git history of
    evals/results/latest.json), one column per run."""
    path = str(RECORDED.relative_to(REPO))
    try:
        versions = critical.file_versions(REPO, path, last)
    except critical.GitError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    runs, skipped = history.decode_versions(versions)
    for line in history.table(runs):
        typer.echo(line)
    for reason in skipped:
        typer.echo(f"skipped {reason}", err=True)
