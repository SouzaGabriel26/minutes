"""`minutes enrich <folder>`: makes a summarized meeting ready for questions: finds its
type and brings the search index up to date. The last part of `minutes summarize`, and the
way to try only that part again.

`minutes prepare <recordings>` does it for every summarized meeting at once.
"""

import logging
import sqlite3
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.adapters.llama_server import DEFAULT_EMBEDDING_MODEL, EMBEDDING_MODELS
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.ports.embedder import EmbedderError
from minutes.ports.llm import LLMProvider
from minutes.ports.repository import MeetingNotFoundError
from minutes.ports.search_index import SearchIndexError
from minutes.rag.cli import (
    Model,
    Recordings,
    fail,
    index,
    local_embedder,
    recordings_folder,
    stop_on_sigterm,
)
from minutes.rag.indexing import refresh_index
from minutes.rag.meeting_type import MeetingTypeError, find_missing_types, find_type

# Choosing a label is a small job: the chat's model, at its lowest effort.
TYPE_MODEL = "sonnet"
TYPE_EFFORT = "low"


class NotReadyError(RuntimeError):
    """What is missing for the meeting to be ready for questions, as a clause."""


def type_llm(model: str) -> LLMProvider:
    return ClaudeCLI(model=model, effort=TYPE_EFFORT, safe_mode=True)


def enrich(
    folder: Annotated[Path, typer.Argument(help="The meeting folder (holds meta.json).")],
    llm: Annotated[str, typer.Option("--llm", help="Claude model to use.")] = TYPE_MODEL,
    model: Model = DEFAULT_EMBEDDING_MODEL,
) -> None:
    """Get a summarized meeting ready for questions: its type and the search index."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        make_ready(folder.resolve(), llm, model)
    except MeetingNotFoundError:
        fail(f"{folder} is not a meeting folder (no meta.json)")
    except (NotReadyError, ValueError, OSError) as e:
        logging.shutdown()  # the app shows the last line: flush the log lines first
        fail(one_line(e))
    typer.echo("STATUS Done")


def prepare(
    recordings: Recordings,
    llm: Annotated[str, typer.Option("--llm", help="Claude model to use.")] = TYPE_MODEL,
    model: Model = DEFAULT_EMBEDDING_MODEL,
) -> None:
    """Get every summarized meeting ready for questions: the missing types and the index."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    stop_on_sigterm()
    folder = recordings_folder(recordings)
    if model not in EMBEDDING_MODELS:  # before paying for any call
        fail(f"unknown embedding model {model!r}: use {' or '.join(EMBEDDING_MODELS)}")
    types = find_missing_types(LocalFolderRepository(folder), type_llm(llm), _status)
    # Without the LLM too: search does not need the types.
    index(folder, model)
    if types.missing:
        logging.shutdown()
        count = (
            "1 meeting has" if len(types.missing) == 1 else f"{len(types.missing)} meetings have"
        )
        fail(one_line(f"{count} no type yet: {types.problem}"))


def make_ready(folder: Path, llm: str = TYPE_MODEL, model: str = DEFAULT_EMBEDDING_MODEL) -> None:
    """Raises `NotReadyError`, and what `repo.load` raises. When only the LLM fails, the
    meeting is indexed all the same."""
    if model not in EMBEDDING_MODELS:
        known = " or ".join(EMBEDDING_MODELS)
        raise NotReadyError(f"unknown embedding model {model!r}: use {known}")
    stop_on_sigterm()
    repo = LocalFolderRepository(folder.parent)
    problem: str | None = None
    try:
        find_type(repo, folder.name, type_llm(llm), _status)
    except MeetingTypeError as e:
        problem = str(e)
    try:
        with (
            local_embedder(model) as embedder,
            SqliteIndex.create_or_open(
                folder.parent / INDEX_NAME, embedder.id, embedder.dimensions
            ) as search_index,
        ):
            # Every meeting is looked at, but only what changed is embedded: this also takes
            # out the ones deleted or transcribed again since the last time.
            report = refresh_index(repo, search_index, embedder, _status, first=folder.name)
    except (EmbedderError, SearchIndexError, sqlite3.Error, OSError) as e:
        damaged = isinstance(e, sqlite3.DatabaseError) and not isinstance(
            e, sqlite3.OperationalError
        )
        hint = " — run minutes index --rebuild" if damaged else ""
        raise NotReadyError(f"the meeting cannot be searched yet: {e}{hint}") from e
    if folder.name in report.outdated:
        raise NotReadyError(
            "the meeting cannot be searched: it was transcribed again after its summary, so "
            "summarize it again"
        )
    # A meeting in which nothing was said is there too, summary or not: with one, it is as
    # ready as it can be.
    if folder.name in report.not_summarized and repo.load(folder.name).summary is None:
        raise NotReadyError("the meeting cannot be searched: summarize it first")
    if folder.name in report.unreadable:
        raise NotReadyError(f"the meeting cannot be read: {report.unreadable[folder.name]}")
    if problem is not None:
        raise NotReadyError(f"the meeting type was not found: {problem}")


def one_line(error: Exception | str) -> str:
    """The app shows only the last line of the output, and some errors have several."""
    return " ".join(str(error).split())


def _status(text: str) -> None:
    typer.echo(f"STATUS {text}")
