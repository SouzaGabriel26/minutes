"""The one door to a language model. The core builds an `LLMRequest`, an adapter
(today `adapters/claude_cli.py`) runs it, and the core never knows which model or
transport answered.

Minimal on purpose: the fixture generator (#11) needs a prompt in and text out,
optionally constrained by a JSON Schema. The summary port (#19) extends it.
"""

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class LLMRequest:
    prompt: str
    system: str | None = None
    # A JSON Schema the answer must follow. Adapters that support structured output
    # enforce it; the caller still validates the text it gets back.
    json_schema: dict[str, Any] | None = None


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


class LLMError(RuntimeError):
    """The provider failed to answer (not signed in, timeout, API error)."""


class LLMProvider(Protocol):
    def complete(self, request: LLMRequest) -> LLMResponse:
        """Raises `LLMError` when no answer came back."""
        ...
