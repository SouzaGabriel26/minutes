"""`minutes summarize <folder>`: the summary job the app runs (ported from
`scripts/summarize.sh`, since removed).

It keeps the job contract in docs/contracts.md: `STATUS <text>` lines on stdout,
a non-zero exit with the error on the last output line, and summary.json then
summary.md, each written atomically, so a SIGTERM to the process group at any point
leaves each file old or new, never partial.

Then it gets the meeting ready for questions (`rag/enrich_cli.py`). When that fails the
summary stays, and `minutes enrich` tries only that part again.
"""

import logging
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.adapters.llama_server import DEFAULT_EMBEDDING_MODEL
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.ports.repository import MeetingNotFoundError
from minutes.ports.summarizer import SummaryError
from minutes.rag.enrich_cli import NotReadyError, make_ready, one_line
from minutes.summary.summarizer import LLMSummarizer, summarize_meeting

# backend/src/minutes/summary/cli.py -> the repository root, or the root of the
# app's pinned copy, which keeps the same layout (frontend/build.sh).
REPO = Path(__file__).resolve().parents[4]
DEFAULT_PROMPT = REPO / "scripts" / "summary-prompt.md"


def summarize(
    folder: Annotated[Path, typer.Argument(help="The meeting folder (holds meta.json).")],
    prompt: Annotated[
        Path, typer.Option("--prompt", help="System prompt file.", show_default=False)
    ] = DEFAULT_PROMPT,
    model: Annotated[
        str | None, typer.Option(help="Model for claude -p. Default: the CLI's own.")
    ] = None,
    embedding_model: Annotated[
        str,
        typer.Option(help="The search index's model.", envvar="MINUTES_EMBEDDING_MODEL"),
    ] = DEFAULT_EMBEDDING_MODEL,
) -> None:
    """Summarize a transcribed meeting with claude -p and get it ready for questions."""
    # Model, tokens, cost and latency on stderr, which the app appends to process.log.
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    folder = folder.resolve()
    try:
        system = prompt.read_text(encoding="utf-8")
        summarize_meeting(
            LocalFolderRepository(folder.parent),
            folder.name,
            LLMSummarizer(ClaudeCLI(model=model), system),
            status=lambda text: typer.echo(f"STATUS {text}"),
        )
    except MeetingNotFoundError:
        _fail(f"{folder} is not a meeting folder (no meta.json)")
    except (SummaryError, ValueError, OSError) as e:
        _fail(str(e))
    try:
        make_ready(folder, model=embedding_model)
    except (NotReadyError, MeetingNotFoundError, ValueError, OSError) as e:
        _fail(f"the summary is saved, but {one_line(e)}")
    typer.echo("STATUS Done")


def _fail(message: str) -> None:
    # The app shows the last output line as the error: flush the log lines first.
    logging.shutdown()
    typer.echo(message)
    raise typer.Exit(1)
