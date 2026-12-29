"""`minutes serve <recordings>`: the chat over HTTP, for the app.

The app starts it at the first question and reads where it listens from its first line of
output. It listens on 127.0.0.1 only and asks for a token made for each run, so no other
user of the Mac and no web page can use it. It stops by itself after a while without
questions; the app starts it again. The protocol is in docs/contracts.md.
"""

import asyncio
import hmac
import json
import logging
import secrets
import socket
import threading
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from types import FrameType
from typing import Annotated, Any, Protocol

import typer
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse

from minutes.domain.chat import Answer, ChatEvent, Question
from minutes.formats.chat_json import AskJson, encode_error, encode_event
from minutes.ports.llm import LLMCancelled
from minutes.ports.search_index import IndexNotMadeError
from minutes.rag.chat import error_message, shown_error

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
# How long a stop waits for the answers being written; they are cancelled after it.
STOP_S = 2


class Chat(Protocol):
    """`rag/conversations.py`."""

    def ask(self, question: Question, cancel: threading.Event) -> Iterator[ChatEvent]: ...

    def compact(self, conversation_id: str, cancel: threading.Event) -> None: ...


class Work:
    """The answers and digests being written: whether anybody is using the server, and
    what to cancel when it stops."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: set[threading.Event] = set()
        self._stopped = False
        self._last = time.monotonic()

    def start(self) -> threading.Event:
        """Set when the work has to stop."""
        cancel = threading.Event()
        with self._lock:
            self._running.add(cancel)
            if self._stopped:
                cancel.set()
        return cancel

    def end(self, cancel: threading.Event) -> None:
        with self._lock:
            self._running.discard(cancel)
            self._last = time.monotonic()

    def idle_s(self) -> float:
        with self._lock:
            return 0.0 if self._running else time.monotonic() - self._last

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            for cancel in list(self._running):
                cancel.set()


class _Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, work: Work) -> None:
        super().__init__(config)
        self._work = work

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        # At once: the app's signal also ends `claude`, and an answer that ends for that
        # was stopped, it did not fail. In a thread, because this interrupts one that may
        # be holding the same locks.
        threading.Thread(target=self._work.stop, daemon=True).start()
        super().handle_exit(sig, frame)


def create_app(
    chat: Chat,
    token: str,
    work: Work,
    lifespan: Callable[[FastAPI], Any] | None = None,
) -> FastAPI:
    def check_token(authorization: Annotated[str, Header()] = "") -> None:
        if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "wrong token")

    # No docs pages: they load scripts from the network.
    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[Depends(check_token)],
        lifespan=lifespan,
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/ask")
    async def ask(body: AskJson) -> StreamingResponse:
        return StreamingResponse(
            _lines(chat, body.to_question(), work), media_type="application/x-ndjson"
        )

    return app


async def _lines(chat: Chat, question: Question, work: Work) -> AsyncIterator[str]:
    """The agent runs in a thread of its own, since it waits on processes. When the client
    goes away this is cancelled, which stops the agent and its LLM call."""
    loop = asyncio.get_running_loop()
    lines: asyncio.Queue[str | None] = asyncio.Queue()
    cancel = work.start()

    def put(line: str | None) -> None:
        try:
            loop.call_soon_threadsafe(lines.put_nowait, line)
        except RuntimeError:
            pass  # the server stopped while the agent was ending

    def answer() -> bool:
        """Whether the answer was written to its end."""
        done = False
        try:
            for event in chat.ask(question, cancel):
                put(encode_event(event))
                done = isinstance(event, Answer)
        except LLMCancelled:
            pass
        except Exception as e:
            if error_message(e) is None:
                log.exception("the question failed")
            put(encode_error(shown_error(e), isinstance(e, IndexNotMadeError)))
        return done

    def run() -> None:
        try:
            done = answer()
        finally:
            work.end(cancel)
            compacting = work.start()
            put(None)
        try:
            # After the stream has ended, so the user has the whole answer and can go on.
            if done:
                chat.compact(question.conversation_id, compacting)
        except Exception:
            log.exception("compacting the conversation failed")
        finally:
            work.end(compacting)

    threading.Thread(target=run, name="ask").start()
    try:
        while (line := await lines.get()) is not None:
            yield line
    finally:
        cancel.set()


def run_server(chat: Chat, idle_s: float) -> None:
    """Serves until it is idle or stopped. Prints `READY {"port", "token"}` first."""
    token, work = secrets.token_urlsafe(32), Work()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async def stop_when_idle() -> None:
            while work.idle_s() < idle_s:
                await asyncio.sleep(min(1.0, idle_s / 4))
            server.should_exit = True

        watch = asyncio.create_task(stop_when_idle())
        yield
        watch.cancel()
        work.stop()

    app = create_app(chat, token, work, lifespan)
    server = _Server(
        # No access log: the app keeps the questions itself.
        uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=STOP_S),
        work,
    )
    with socket.socket() as listener:
        listener.bind((HOST, 0))
        # From here on a connection waits instead of being refused, so READY is true.
        listener.listen()
        port = listener.getsockname()[1]
        typer.echo(f"READY {json.dumps({'port': port, 'token': token})}")
        server.run(sockets=[listener])
