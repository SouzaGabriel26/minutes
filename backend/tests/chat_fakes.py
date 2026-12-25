"""The dataset's meetings indexed with a fake embedding model, and an LLM that follows a script."""

import json
import threading
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.ports.embedder import Document
from minutes.ports.llm import LLMError, LLMRequest, LLMResponse
from minutes.rag.indexing import refresh_index
from minutes.rag.tools import MeetingTools

LIBRARY = Path(__file__).parents[2] / "fixtures" / "library" / "meetings"
# When the dataset's questions are asked.
NOW = datetime.fromisoformat("2026-10-30T18:00:00-03:00")


class LetterEmbedder:
    """The vector counts a few letters, so finding things is up to the exact words."""

    id = "fake"
    dimensions = 5

    def embed_documents(self, documents: Sequence[Document]) -> list[list[float]]:
        return [self.embed_query(d.text) for d in documents]

    def embed_query(self, text: str) -> list[float]:
        return [1.0 + text.count(c) for c in "aeiou"]


def index_folder(root: Path) -> None:
    embedder = LetterEmbedder()
    with SqliteIndex.create_or_open(root / INDEX_NAME, "fake", 5) as index:
        refresh_index(LocalFolderRepository(root), index, embedder, lambda _: None)


def tools(root: Path, index: SqliteIndex, scope: str | None = None) -> MeetingTools:
    return MeetingTools(LocalFolderRepository(root), index, LetterEmbedder(), scope, NOW.tzinfo)


Reply = str | Callable[[LLMRequest], str]


class ScriptedLLM:
    """`decisions` are the calls of each decide step, then no calls; `answer` is streamed
    in small pieces. Either can look at the request first."""

    def __init__(
        self, decisions: Sequence[list[dict[str, Any]] | Reply] = (), answer: Reply = "Ok."
    ) -> None:
        self._decisions = list(decisions)
        self._answer = answer
        self.requests: list[LLMRequest] = []
        self.streaming = threading.Event()

    def purposes(self) -> list[str]:
        return [r.purpose for r in self.requests]

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        assert request.json_schema is not None
        reply = self._decisions.pop(0) if self._decisions else []
        if callable(reply):
            reply = reply(request)
        return _response(reply if isinstance(reply, str) else json.dumps({"calls": reply}))

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        self.requests.append(request)
        self.streaming.set()
        text = self._answer(request) if callable(self._answer) else self._answer
        for i in range(0, len(text), 3):
            on_text(text[i : i + 3])
        return _response(text)


class TypingLLM:
    """Answers with this type; None fails the call."""

    def __init__(
        self, type: str | None = "kickoff", before_answer: Callable[[], None] = lambda: None
    ) -> None:
        self.type, self.before_answer = type, before_answer
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        self.before_answer()
        if self.type is None:
            raise LLMError("claude -p failed: not signed in")
        return LLMResponse(json.dumps({"type": self.type}), "fake", 1)

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        raise AssertionError("not streamed")


def _response(text: str) -> LLMResponse:
    return LLMResponse(text=text, model="fake", latency_ms=1)


def number_of(prompt: str, words: str) -> int:
    """The [n] of the first result whose text, or its line above, has these words."""
    number = 0
    for line in prompt.split("# Results", 1)[1].splitlines():
        if line.startswith("[") and line[1 : line.index("]")].isdigit():
            number = int(line[1 : line.index("]")])
        if words in line and number:
            return number
    raise AssertionError(f"{words!r} is not in the results")
