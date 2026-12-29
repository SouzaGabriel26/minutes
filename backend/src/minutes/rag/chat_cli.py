"""`minutes ask <recordings> <question>` and `minutes serve <recordings>`.

The agent and the web server are imported by the commands that use them: LangGraph and
FastAPI take a while to load, and every job of the app starts this program.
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
    stop_on_sigterm,
)

ChatModel = Annotated[str, typer.Option("--llm", help="Claude model that answers.")]
# Longer than the embedding model's own 5 minutes, so an open chat costs little memory
# before the process goes away too.
IDLE_S = 600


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


def serve(
    recordings: Recordings,
    llm: ChatModel = "sonnet",
    model: Model = DEFAULT_EMBEDDING_MODEL,
    idle: Annotated[
        float, typer.Option(min=1, help="Stop after this many seconds without a question.")
    ] = IDLE_S,
) -> None:
    """Answer questions over HTTP on this computer only, for the app."""
    from minutes.adapters.chats_folder import ChatsFolder
    from minutes.api import run_server
    from minutes.rag.chat import answerer, chat_llm
    from minutes.rag.conversations import Conversations

    # The server ends by itself on SIGTERM and then passes it on: this stops the model.
    stop_on_sigterm()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    folder = recordings_folder(recordings)
    with local_embedder(model) as embedder:
        model_of_chat = chat_llm(llm)
        answer = answerer(folder, embedder, model_of_chat)
        run_server(Conversations(ChatsFolder(folder), answer, model_of_chat), idle)


def _ending(answer: Answer) -> str:
    lines = ["", ""] if answer.sources else [""]
    lines += [_source(s) for s in answer.sources]
    return "\n".join([*lines, f"({answer.outcome})"])


def _source(source: Source) -> str:
    at = "" if source.start_ms is None else f" at {format_hms(source.start_ms)}"
    kind = source.kind or f"meeting, {source.state}"
    return f"[{source.number}] {source.title}, {source.meeting_id}{at} ({kind})"
