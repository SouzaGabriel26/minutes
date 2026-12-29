"""`Embedder` over llama.cpp's `llama-server`, running a local model on Metal
(setup.sh installs the tool and downloads the model next to the Whisper one).

The server starts at the first text and stops with `close()`, so indexing many
meetings loads the model once. A process that stays open (the chat's API) does not
have to close it: after IDLE_S without a request the server unloads the model by
itself, and loads it again at the next one.

It listens on 127.0.0.1 only, with a key made for each run, and never uses the network.
"""

import http.client
import json
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Self

from minutes.adapters.claude_cli import find_executable
from minutes.adapters.whisper_cpp import MODELS, NICE
from minutes.ports.embedder import Document, EmbedderError

HOST = "127.0.0.1"
# Tokens the model can hold per text. A speech chunk is about 300.
CONTEXT_TOKENS = 2048
# The longest text it is given; the rest of a longer one, such as a huge pasted note, is
# cut (exact words still find it). A few under the context, which Qwen3 cannot fill up.
MAX_TOKENS = CONTEXT_TOKENS - 8
# Texts embedded at the same time.
SLOTS = 4
# Texts per request: enough to keep the slots busy, small enough to report progress.
BATCH = 32
IDLE_S = 300
START_TIMEOUT_S = 120  # the first load after a restart reads the model from disk
REQUEST_TIMEOUT_S = 300


@dataclass(frozen=True, slots=True)
class EmbeddingModel:
    """A GGUF file and how its authors say to prompt it."""

    name: str
    file: str
    dimensions: int
    pooling: str
    query: str  # template with {text}
    document: str  # template with {title} and {text}


EMBEDDING_GEMMA_2 = EmbeddingModel(
    name="embeddinggemma-2",
    file="embeddinggemma-2-Q8_0.gguf",
    dimensions=768,
    pooling="mean",
    query="task: search result | query: {text}",
    document="title: {title} | text: {text}",
)
QWEN3_EMBEDDING = EmbeddingModel(
    name="qwen3-embedding-0.6b",
    file="Qwen3-Embedding-0.6B-Q8_0.gguf",
    dimensions=1024,
    pooling="last",
    query="Instruct: Given a question about the user's meetings, retrieve the passages "
    "that answer it\nQuery:{text}",
    document="{title}\n{text}",
)
EMBEDDING_MODELS = {m.name: m for m in (EMBEDDING_GEMMA_2, QWEN3_EMBEDDING)}
DEFAULT_EMBEDDING_MODEL = EMBEDDING_GEMMA_2.name

Popen = Callable[..., "subprocess.Popen[bytes]"]


class LlamaServer:
    """Implements `minutes.ports.embedder.Embedder`. Use it in a `with`, or call `close()`."""

    def __init__(
        self,
        model: EmbeddingModel = EMBEDDING_GEMMA_2,
        folder: Path = MODELS,
        executable: str | None = None,  # default: found on PATH and Homebrew's folders
        popen: Popen = subprocess.Popen,
        start_timeout_s: float = START_TIMEOUT_S,
    ) -> None:
        self._model = model
        self._file = folder / model.file
        self._executable = executable or find_executable("llama-server")
        self._popen = popen
        self._start_timeout_s = start_timeout_s
        self._process: subprocess.Popen[bytes] | None = None
        self._log: IO[bytes] | None = None
        self._port = 0
        self._key = ""
        # The chat's API may embed two questions at once, and must start one server.
        self._lock = threading.Lock()
        self._closed = False

    @property
    def id(self) -> str:
        return f"{self._model.file} ({self._model.document!r})"

    @property
    def dimensions(self) -> int:
        return self._model.dimensions

    def embed_documents(self, documents: Sequence[Document]) -> list[list[float]]:
        texts = [
            self._model.document.format(title=" ".join(d.title.split()) or "none", text=d.text)
            for d in documents
        ]
        return [v for i in range(0, len(texts), BATCH) for v in self._embed(texts[i : i + BATCH])]

    def embed_query(self, text: str) -> list[float]:
        return self._embed([self._model.query.format(text=text)])[0]

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Stops the server, if it started, for good: a text still waiting in another
        thread fails instead of starting a server that nobody would stop."""
        self._closed = True  # before stopping; `_start` looks at it after starting
        self._stop()

    def _stop(self) -> None:
        process, self._process = self._process, None
        log, self._log = self._log, None
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if log is not None:
            log.close()

    def _embed(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            self._start()
            answer = self._post("/v1/embeddings", {"input": [self._fitting(t) for t in texts]})
        try:
            vectors = {item["index"]: item["embedding"] for item in answer["data"]}
            found = [vectors[i] for i in range(len(texts))]
        except (KeyError, TypeError) as e:
            raise EmbedderError(f"llama-server: unexpected answer ({e!r})") from e
        if any(len(v) != self.dimensions for v in found):
            raise EmbedderError(
                f"{self._file.name} gives vectors of {len(found[0])} numbers, "
                f"not {self.dimensions}: is it the right model?"
            )
        return found

    def _fitting(self, text: str) -> str | list[int]:
        """The text itself, or its first MAX_TOKENS tokens. A token is at least one
        byte, so only a text with more bytes than that has to be counted."""
        if len(text.encode()) < MAX_TOKENS - 2:  # room for the start and end tokens
            return text
        answer = self._post("/tokenize", {"content": text, "add_special": True})
        try:
            tokens = list(answer["tokens"])
        except (KeyError, TypeError) as e:
            raise EmbedderError(f"llama-server: unexpected answer ({e!r})") from e
        # The last token closes the text for the model, so it is kept.
        return text if len(tokens) <= MAX_TOKENS else [*tokens[: MAX_TOKENS - 1], tokens[-1]]

    def _start(self) -> None:
        self._check_open()
        if self._process is not None:
            if self._process.poll() is None:
                return
            self._stop()  # it died since the last text: start another
        if not Path(self._executable).is_absolute():
            raise EmbedderError("Missing llama-server — run setup.sh")
        if not self._file.exists():
            raise EmbedderError(f"Missing embedding model {self._file} — run setup.sh")
        self._port, self._key = _free_port(), secrets.token_hex(16)
        # A file, not a pipe: nobody reads a pipe while the server runs, and it would fill up.
        self._log = tempfile.TemporaryFile()
        try:
            process = self._process = self._popen(
                [*NICE, self._executable, *self._arguments()],
                stdin=subprocess.DEVNULL,
                stdout=self._log,
                stderr=subprocess.STDOUT,
                # In the environment because any user can read a command line.
                env={**os.environ, "LLAMA_API_KEY": self._key},
            )
        except OSError as e:
            self._stop()
            raise EmbedderError(f"cannot run {self._executable}: {e}") from e
        try:
            self._check_open()  # closed meanwhile: it may have missed this process
            self._wait_until_ready(process)
        except BaseException:  # a cancel too: the server must not outlive the job
            self._stop()
            raise

    def _check_open(self) -> None:
        if self._closed:
            raise EmbedderError("The embedding model was closed")

    def _arguments(self) -> list[str]:
        return [
            *("-m", str(self._file), "--embedding", "--pooling", self._model.pooling),
            *("--host", HOST, "--port", str(self._port), "--offline", "--no-ui"),
            *("--parallel", str(SLOTS), "--ctx-size", str(SLOTS * CONTEXT_TOKENS)),
            # A text is embedded in one piece, so it has to fit in one batch.
            *("--batch-size", str(CONTEXT_TOKENS), "--ubatch-size", str(CONTEXT_TOKENS)),
            *("--sleep-idle-seconds", str(IDLE_S)),
        ]

    def _wait_until_ready(self, process: "subprocess.Popen[bytes]") -> None:
        deadline = time.monotonic() + self._start_timeout_s
        while time.monotonic() < deadline:
            if process.poll() is not None:
                reason = self._error_in_log()
                # What a llama.cpp older than the model, or than one of the options, says.
                old = "unknown model arch" in reason or "invalid argument" in reason
                hint = " — run brew upgrade llama.cpp" if old else ""
                raise EmbedderError(f"llama-server did not start: {reason}{hint}")
            try:
                if self._request("GET", "/health", None, timeout_s=5)[0] == 200:
                    return
            except (OSError, http.client.HTTPException):
                pass  # not listening yet
            time.sleep(0.1)
        raise EmbedderError(f"llama-server was not ready after {self._start_timeout_s:g} s")

    def _error_in_log(self) -> str:
        if self._log is None:
            return "no output"
        self._log.seek(0)
        lines = self._log.read().decode("utf-8", errors="replace").strip().splitlines()
        # The first error is the reason; the ones after it only say that it is giving up.
        errors = [line for line in lines if "error" in line.lower() or " E " in line]
        return (errors[:1] or lines[-1:] or ["no output"])[0].strip()

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        try:
            status, data = self._request("POST", path, body, REQUEST_TIMEOUT_S)
            answer = json.loads(data)
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise EmbedderError(f"llama-server did not answer: {e!r}") from e
        if status != 200:
            raise EmbedderError(f"llama-server answered {status}: {data.decode()[:300]}")
        return answer

    def _request(
        self, method: str, path: str, body: dict[str, Any] | None, timeout_s: float
    ) -> tuple[int, bytes]:
        # http.client and not urllib, which would send this to the user's HTTP proxy.
        connection = http.client.HTTPConnection(HOST, self._port, timeout=timeout_s)
        try:
            connection.request(
                method,
                path,
                None if body is None else json.dumps(body),
                {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
            )
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])
