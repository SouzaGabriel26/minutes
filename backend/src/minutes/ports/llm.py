"""The one door to a language model. The core builds an `LLMRequest`, an adapter
(today `adapters/claude_cli.py`) runs it, and the core never knows which model or
transport answered.

A prompt in and text out, whole (`complete`, optionally constrained by a JSON Schema)
or as it is written (`stream`), plus what the call cost. Every provider logs each call,
failed ones included, with its `purpose`, so a log line says which step spent the tokens.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class LLMRequest:
    prompt: str
    system: str | None = None
    # A JSON Schema the answer must follow. Adapters that support structured output
    # enforce it; the caller still validates the text it gets back.
    json_schema: dict[str, Any] | None = None
    # What the call is for ("summary", "judge", "fixture"), only for the log line.
    purpose: str = "llm"
    # For somebody waiting in front of the screen: a limit under the provider's own, and
    # a way to stop the call from another thread.
    timeout_s: float | None = None
    cancel: threading.Event | None = None


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """What one call returned and what it cost. Usage fields are None when the
    provider does not report them."""

    text: str
    model: str | None
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None

    @property
    def tokens(self) -> int:
        return (self.input_tokens or 0) + (self.output_tokens or 0)


class LLMError(RuntimeError):
    """The provider failed to answer (not signed in, timeout, API error)."""


class LLMCancelled(Exception):
    """The request's `cancel` was set. Not an `LLMError`: nothing went wrong."""


class LLMProvider(Protocol):
    def complete(self, request: LLMRequest) -> LLMResponse:
        """Logs the call (purpose, model, tokens, cost, latency) and raises
        `LLMError` when no answer came back."""
        ...

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        """`complete` for plain text (no `json_schema`), giving `on_text` each piece as it
        arrives. The response has the whole text again."""
        ...
