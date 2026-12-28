"""`minutes index <recordings>` and `minutes search <recordings> <question>`.

`index` keeps the job contract in docs/contracts.md: `STATUS <text>` lines on stdout,
a non-zero exit with the error on the last output line, and an index that is
consistent when the job is killed at any point.
"""

import json
import signal
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.llama_server import DEFAULT_EMBEDDING_MODEL, EMBEDDING_MODELS, LlamaServer
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.domain.chunk import ChunkKind
from minutes.domain.search import SearchFilter, SearchHit, SearchMode
from minutes.formats.timestamps import format_hms
from minutes.ports.embedder import EmbedderError
from minutes.ports.search_index import SearchIndexError
from minutes.rag.indexing import refresh_index
from minutes.rag.search import DEFAULT_LIMIT, DEFAULT_MODE
from minutes.rag.search import search as find

Recordings = Annotated[
    Path, typer.Argument(help="The folder that holds the meeting folders.", show_default=False)
]
Model = Annotated[
    str,
    typer.Option(
        help=f"Embedding model: {', '.join(EMBEDDING_MODELS)}.", envvar="MINUTES_EMBEDDING_MODEL"
    ),
]


def index(
    recordings: Recordings,
    model: Model = DEFAULT_EMBEDDING_MODEL,
    rebuild: Annotated[
        bool, typer.Option("--rebuild", help="Embed every meeting again, not only what changed.")
    ] = False,
) -> None:
    """Index the summarized meetings for search, and drop the ones that are gone."""
    stop_on_sigterm()
    folder = recordings_folder(recordings)
    started = time.monotonic()
    try:
        with (
            local_embedder(model) as embedder,
            SqliteIndex.create_or_open(
                folder / INDEX_NAME, embedder.id, embedder.dimensions, rebuild
            ) as search_index,
        ):
            report = refresh_index(
                LocalFolderRepository(folder),
                search_index,
                embedder,
                status=lambda text: typer.echo(f"STATUS {text}"),
            )
    except sqlite3.OperationalError as e:  # locked, or a full disk: the file may be fine
        fail(f"cannot write the search index: {e}")
    except sqlite3.DatabaseError as e:
        fail(f"the search index is damaged ({e}) — run minutes index --rebuild")
    except (EmbedderError, SearchIndexError, OSError) as e:
        fail(str(e))
    for meeting_id, reason in report.unreadable.items():
        typer.echo(f"skipped {meeting_id}: {reason}", err=True)
    for meeting_id in report.outdated:
        typer.echo(f"not searchable, transcribed again after its summary: {meeting_id}", err=True)
    # For the app, which shows them (docs/contracts.md).
    typer.echo(f"OUTDATED {json.dumps(sorted(report.outdated))}")
    size = (folder / INDEX_NAME).stat().st_size / 1_000_000
    typer.echo(
        f"{len(report.indexed)} indexed ({report.chunks} chunks), "
        f"{len(report.unchanged)} unchanged, {len(report.removed)} removed, "
        f"{len(report.not_summarized)} without a summary, {len(report.outdated)} to summarize "
        f"again, {len(report.unreadable)} unreadable; "
        f"{time.monotonic() - started:.1f} s, index {size:.1f} MB"
    )
    typer.echo("STATUS Done")


def search(
    recordings: Recordings,
    question: Annotated[str, typer.Argument(help="What to look for.", show_default=False)],
    mode: Annotated[
        SearchMode, typer.Option(help="By meaning, by exact words, or both.")
    ] = DEFAULT_MODE,
    meeting: Annotated[
        list[str] | None, typer.Option(help="Only this meeting folder. Repeat for more.")
    ] = None,
    person: Annotated[
        str | None, typer.Option(help='Only what this person said or has to do; "me" is you.')
    ] = None,
    kind: Annotated[
        list[ChunkKind] | None, typer.Option(help="Only this kind of chunk. Repeat for more.")
    ] = None,
    since: Annotated[
        datetime | None,
        typer.Option(formats=["%Y-%m-%d"], help="From this day on, in this Mac's time zone."),
    ] = None,
    until: Annotated[
        datetime | None, typer.Option(formats=["%Y-%m-%d"], help="Up to this day, included.")
    ] = None,
    limit: Annotated[int, typer.Option(min=1, help="How many chunks to show.")] = DEFAULT_LIMIT,
    model: Model = DEFAULT_EMBEDDING_MODEL,
) -> None:
    """Search the indexed meetings from the terminal."""
    stop_on_sigterm()
    folder = recordings_folder(recordings)
    try:
        # The day after, before the time zone is set: a day is not always 24 hours.
        end = (until + timedelta(days=1)).astimezone() if until else None
    except OverflowError as e:
        raise typer.BadParameter(f"--until is too far away: {until:%Y-%m-%d}") from e
    where = SearchFilter(
        meetings=frozenset(meeting) if meeting else None,
        kinds=frozenset(kind) if kind else None,
        person=person,
        since=since.astimezone() if since else None,
        until=end,
    )
    try:
        with (
            local_embedder(model) as embedder,
            SqliteIndex.open(folder / INDEX_NAME, embedder.id) as search_index,
        ):
            hits = find(search_index, embedder, question, where, mode, limit)
    except sqlite3.Error as e:
        # SQLite gives a damaged word index the same error class as a locked file.
        hint = "" if "locked" in str(e) else " — run minutes index --rebuild"
        fail(f"cannot read the search index: {e}{hint}")
    except (EmbedderError, SearchIndexError) as e:
        fail(str(e))
    for i, hit in enumerate(hits, 1):
        typer.echo(_shown(i, hit))
    if not hits:
        typer.echo("Nothing found")


def _shown(place: int, hit: SearchHit) -> str:
    chunk = hit.chunk
    at = "" if chunk.start_ms is None else f" at {format_hms(chunk.start_ms)}"
    text = chunk.text.replace("\n", "\n   ")
    return f"{place}. [{chunk.kind}] {chunk.meeting_id}{at} (score {hit.score:.3f})\n   {text}\n"


def local_embedder(name: str) -> LlamaServer:
    if name not in EMBEDDING_MODELS:
        fail(f"unknown embedding model {name!r}: use {' or '.join(EMBEDDING_MODELS)}")
    return LlamaServer(EMBEDDING_MODELS[name])


def recordings_folder(recordings: Path) -> Path:
    # A mistyped folder would look like one with no meetings.
    if not recordings.is_dir():
        fail(f"{recordings} is not a folder")
    return recordings.resolve()


def stop_on_sigterm() -> None:
    # SystemExit unwinds the stack, so the model's server is stopped too.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))


def fail(message: str) -> None:
    typer.echo(message)
    raise typer.Exit(1)
