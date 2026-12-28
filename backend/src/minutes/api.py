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
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

import typer
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse

from minutes.formats.chat_json import AskJson, encode_error, encode_event
from minutes.ports.llm import LLMCancelled
from minutes.ports.search_index import IndexNotMadeError
from minutes.rag.chat import Answerer, error_message

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
# How long a stop waits for the answers being written; they are cancelled after it.
STOP_S = 2


class Activity:
    """Whether anybody is using the server."""

    def __init__(self) -> None:
        self._running = 0
        self._last = time.monotonic()

    def __enter__(self) -> None:
        self._running += 1

    def __exit__(self, *_: object) -> None:
        self._running -= 1
        self._last = time.monotonic()

    def idle_s(self) -> float:
        return 0.0 if self._running else time.monotonic() - self._last


def create_app(
    answer: Answerer,
    token: str,
    activity: Activity,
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
        return StreamingResponse(_lines(answer, body, activity), media_type="application/x-ndjson")

    return app


async def _lines(answer: Answerer, body: AskJson, activity: Activity) -> AsyncIterator[str]:
    """The agent runs in a thread of its own, since it waits on processes. When the client
    goes away this is cancelled, which stops the agent and its LLM call."""
    loop = asyncio.get_running_loop()
    lines: asyncio.Queue[str | None] = asyncio.Queue()
    cancel = threading.Event()

    def put(line: str | None) -> None:
        try:
            loop.call_soon_threadsafe(lines.put_nowait, line)
        except RuntimeError:
            pass  # the server stopped while the agent was ending

    def work() -> None:
        try:
            for event in answer(body.ask(), cancel):
                put(encode_event(event))
        except LLMCancelled:
            pass
        except Exception as e:
            message = error_message(e)
            if message is None:
                log.exception("the question failed")
                message = "Something went wrong while answering"
            put(encode_error(message, isinstance(e, IndexNotMadeError)))
        finally:
            put(None)

    with activity:
        thread = threading.Thread(target=work, name="ask")
        thread.start()
        try:
            while (line := await lines.get()) is not None:
                yield line
        finally:
            cancel.set()


def run_server(answer: Answerer, idle_s: float) -> None:
    """Serves until it is idle or stopped. Prints `READY {"port", "token"}` first."""
    token, activity = secrets.token_urlsafe(32), Activity()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        async def stop_when_idle() -> None:
            while activity.idle_s() < idle_s:
                await asyncio.sleep(min(1.0, idle_s / 4))
            server.should_exit = True

        watch = asyncio.create_task(stop_when_idle())
        yield
        watch.cancel()

    app = create_app(answer, token, activity, lifespan)
    server = uvicorn.Server(
        # No access log: the app keeps the questions itself.
        uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=STOP_S)
    )
    with socket.socket() as listener:
        listener.bind((HOST, 0))
        # From here on a connection waits instead of being refused, so READY is true.
        listener.listen()
        port = listener.getsockname()[1]
        typer.echo(f"READY {json.dumps({'port': port, 'token': token})}")
        server.run(sockets=[listener])
