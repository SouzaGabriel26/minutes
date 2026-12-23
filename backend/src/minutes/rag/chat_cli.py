"""`minutes ask <recordings> <question>`.

The agent is imported by the command that uses it: LangGraph takes a while to load, and
every job of the app starts this program.
"""

import logging
import signal
import sys
import threading
from datetime import datetime
from typing import Annotated

import typer

from minutes.adapters.llama_server import DEFAULT_EMBEDDING_MODEL
from minutes.domain.chat import Answer, Ask, Source, Step, TextPiece
from minutes.formats.timestamps import format_hms
from minutes.rag.cli import (
    Model,
    Recordings,
    fail,
    local_embedder,
    recordings_folder,
)

ChatModel = Annotated[str, typer.Option("--llm", help="Claude model that answers.")]


def ask(
    recordings: Recordings,
    question: Annotated[str, typer.Argument(help="The question.", show_default=False)],
    meeting: Annotated[
        str | None,
        typer.Option(help="Ask inside this meeting folder, which is then all that is read."),
    ] = None,
    now: Annotated[
        datetime | None,
        typer.Option(
            formats=["%Y-%m-%dT%H:%M:%S%z"],
            help="When it is asked, with a UTC offset, for a library from another time.",
        ),
    ] = None,
    llm: ChatModel = "sonnet",
    model: Model = DEFAULT_EMBEDDING_MODEL,
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="Show each LLM call's tokens and time.")
    ] = False,
) -> None:
    """Ask your meetings a question. The answer cites where each thing was said."""
    from minutes.rag.chat import answerer, chat_llm, error_message

    folder = recordings_folder(recordings)
    embedder = local_embedder(model)
    cancel = threading.Event()

    def stop(number: int, _: object) -> None:
        # Leaving waits for the step that is running, so whatever it waits on ends first.
        cancel.set()
        embedder.close()
        sys.exit(128 + number)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logging.basicConfig(level=logging.INFO if verbose else logging.ERROR, format="%(message)s")
    writing = False
    try:
        with embedder:
            for event in answerer(folder, embedder, chat_llm(llm), now)(
                Ask(question, meeting), cancel
            ):
                match event:
                    case Step():
                        typer.echo(f"· {event.label}", err=True)
                    case TextPiece():
                        typer.echo(event.text, nl=False)
                        writing = True
                    case Answer():
                        typer.echo(_ending(event))
    except Exception as e:
        message = error_message(e)
        if message is None:
            raise
        if writing:
            typer.echo()  # the error has the last line for itself
        fail(message)


def _ending(answer: Answer) -> str:
    lines = ["", ""] if answer.sources else [""]
    lines += [_source(s) for s in answer.sources]
    return "\n".join([*lines, f"({answer.outcome})"])


def _source(source: Source) -> str:
    at = "" if source.start_ms is None else f" at {format_hms(source.start_ms)}"
    kind = source.kind or f"meeting, {source.state}"
    return f"[{source.number}] {source.title}, {source.meeting_id}{at} ({kind})"
