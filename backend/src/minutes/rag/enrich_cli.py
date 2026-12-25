"""`minutes enrich <folder>`: makes a summarized meeting ready for questions, with its type,
a sentence of context per chunk and an up-to-date search index. The last part of
`minutes summarize`, and the way to try only that part again.
"""

import logging
import sqlite3
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.llama_server import DEFAULT_EMBEDDING_MODEL
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.ports.embedder import EmbedderError
from minutes.ports.repository import MeetingNotFoundError
from minutes.ports.search_index import SearchIndexError
from minutes.rag.chat import CHAT_MODEL, chat_llm
from minutes.rag.cli import Model, fail, local_embedder, stop_on_sigterm
from minutes.rag.enrichment import EnrichmentError, enrich_meeting
from minutes.rag.indexing import refresh_index


class NotReadyError(RuntimeError):
    """What is missing for the meeting to be ready for questions."""


def enrich(
    folder: Annotated[Path, typer.Argument(help="The meeting folder (holds meta.json).")],
    llm: Annotated[str, typer.Option("--llm", help="Claude model to use.")] = CHAT_MODEL,
    model: Model = DEFAULT_EMBEDDING_MODEL,
) -> None:
    """Get a summarized meeting ready for questions: its type, its chunks' context, the index."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        make_ready(folder.resolve(), llm, model)
    except MeetingNotFoundError:
        fail(f"{folder} is not a meeting folder (no meta.json)")
    except (NotReadyError, ValueError, OSError) as e:
        logging.shutdown()  # the app shows the last line: flush the log lines first
        fail(str(e))
    typer.echo("STATUS Done")


def make_ready(folder: Path, llm: str = CHAT_MODEL, model: str = DEFAULT_EMBEDDING_MODEL) -> None:
    """Raises `NotReadyError`, and what `repo.load` raises. When only the LLM fails, the
    meeting is indexed all the same: found less well is better than not found."""
    stop_on_sigterm()
    repo = LocalFolderRepository(folder.parent)
    problem: str | None = None
    try:
        enrich_meeting(repo, folder.name, chat_llm(llm), _status)
    except EnrichmentError as e:
        problem = str(e)
    try:
        with (
            local_embedder(model) as embedder,
            SqliteIndex.create_or_open(
                folder.parent / INDEX_NAME, embedder.id, embedder.dimensions
            ) as index,
        ):
            # Every meeting is looked at, but only what changed is embedded: this also takes
            # out the ones deleted or transcribed again since the last time.
            report = refresh_index(repo, index, embedder, _status)
    except (EmbedderError, SearchIndexError, sqlite3.Error, OSError) as e:
        raise NotReadyError(f"cannot index it for questions: {e}") from e
    if folder.name in report.outdated:
        raise NotReadyError("it was transcribed again after its summary: summarize it again")
    if folder.name in report.unreadable:
        raise NotReadyError(f"cannot read it: {report.unreadable[folder.name]}")
    if problem is not None:
        raise NotReadyError(f"cannot find its type and context: {problem}")


def _status(text: str) -> None:
    typer.echo(f"STATUS {text}")
