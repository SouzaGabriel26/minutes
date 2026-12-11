"""`LLMProvider` backed by the `claude` CLI (`claude -p`), the same tool
`scripts/summarize.sh` uses, so calls run on the user's logged-in Claude account.

`--output-format json` wraps the answer in an envelope with usage and cost:
`{"result": str, "is_error": bool, "usage": {...}, "total_cost_usd": float,
"modelUsage": {"<model>": {...}}, "structured_output": ...}`. With `--json-schema`
the validated object arrives in `structured_output` (older builds put it in
`result` as text), so both are read.
"""

import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from typing import Any

from minutes.ports.llm import LLMError, LLMRequest, LLMResponse

log = logging.getLogger(__name__)

# A fixture script is a few thousand output tokens; long answers take minutes.
DEFAULT_TIMEOUT_S = 600

# Where Claude Code's installers put `claude`. The app starts jobs with launchd's
# short PATH, which has none of these, so summarize.sh adds them too.
EXTRA_PATH = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin")

Runner = Callable[..., subprocess.CompletedProcess[str]]


def find_executable(name: str = "claude") -> str:
    """`name` resolved on PATH plus `EXTRA_PATH`; `name` itself when not found, so
    the call fails with the usual "not found" `LLMError`."""
    dirs = [os.environ.get("PATH", ""), *(os.path.expanduser(d) for d in EXTRA_PATH)]
    return shutil.which(name, path=os.pathsep.join(d for d in dirs if d)) or name


class ClaudeCLI:
    def __init__(
        self,
        model: str | None = None,
        executable: str | None = None,  # default: `find_executable()`
        timeout_s: float = DEFAULT_TIMEOUT_S,
        run: Runner = subprocess.run,  # injected so tests never start the real CLI
    ) -> None:
        self._model = model
        self._executable = executable or find_executable()
        self._timeout_s = timeout_s
        self._run = run

    def command(self, request: LLMRequest) -> list[str]:
        # No tools and no MCP servers: this is a plain completion, not an agent.
        # Session persistence off so fixture runs don't fill the user's history.
        cmd = [
            self._executable,
            "-p",
            "--output-format",
            "json",
            "--tools",
            "",
            "--strict-mcp-config",
            "--no-session-persistence",
        ]
        if self._model:
            cmd += ["--model", self._model]
        if request.system is not None:
            cmd += ["--system-prompt", request.system]
        if request.json_schema is not None:
            cmd += ["--json-schema", json.dumps(request.json_schema)]
        return cmd

    def complete(self, request: LLMRequest) -> LLMResponse:
        started = time.monotonic()
        try:
            response = self._complete(request, started)
        except LLMError as e:
            log.warning(
                "llm call purpose=%s failed latency_ms=%d error=%s",
                request.purpose,
                _elapsed_ms(started),
                e,
            )
            raise
        log.info(
            "llm call purpose=%s model=%s input_tokens=%s output_tokens=%s cost_usd=%s "
            "latency_ms=%d",
            request.purpose,
            response.model,
            response.input_tokens,
            response.output_tokens,
            response.cost_usd,
            response.latency_ms,
        )
        return response

    def _complete(self, request: LLMRequest, started: float) -> LLMResponse:
        # A neutral working directory keeps the repo's CLAUDE.md out of the context.
        # (--bare would skip it too, but it also ignores the OAuth login.)
        with tempfile.TemporaryDirectory(prefix="minutes-llm-") as cwd:
            try:
                proc = self._run(
                    self.command(request),
                    input=request.prompt,
                    capture_output=True,
                    text=True,
                    timeout=self._timeout_s,
                    cwd=cwd,
                )
            except FileNotFoundError as e:
                raise LLMError(f"{self._executable} not found: install Claude Code") from e
            except subprocess.TimeoutExpired as e:
                raise LLMError(f"claude -p timed out after {self._timeout_s:.0f} s") from e
        return parse_envelope(proc.stdout, proc.stderr, proc.returncode, _elapsed_ms(started))


def _elapsed_ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def parse_envelope(stdout: str, stderr: str, returncode: int, latency_ms: int) -> LLMResponse:
    """Pure: turns the CLI's output into an `LLMResponse` or raises `LLMError`."""
    try:
        envelope = json.loads(stdout)
    except json.JSONDecodeError:
        envelope = None
    if not isinstance(envelope, dict):
        detail = _last_line(stderr) or _last_line(stdout) or f"exit code {returncode}"
        raise LLMError(f"claude -p failed: {detail}")
    if envelope.get("is_error") or returncode != 0:
        detail = envelope.get("result") or _last_line(stderr) or f"exit code {returncode}"
        raise LLMError(f"claude -p failed: {detail}")

    structured = envelope.get("structured_output")
    text = json.dumps(structured, ensure_ascii=False) if structured is not None else None
    if text is None:
        result = envelope.get("result")
        if not isinstance(result, str):
            raise LLMError("claude -p returned no result")
        text = result

    usage = envelope.get("usage") if isinstance(envelope.get("usage"), dict) else {}
    cost = envelope.get("total_cost_usd")
    return LLMResponse(
        text=text,
        model=_model_name(envelope.get("modelUsage")),
        latency_ms=latency_ms,
        input_tokens=_input_tokens(usage),
        output_tokens=_int(usage.get("output_tokens")),
        cost_usd=float(cost) if isinstance(cost, int | float) else None,
    )


def _input_tokens(usage: dict[str, Any]) -> int | None:
    # Cached prompt tokens are billed separately but are still input.
    parts = [
        _int(usage.get(k))
        for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    ]
    known = [p for p in parts if p is not None]
    return sum(known) if known else None


def _model_name(model_usage: object) -> str | None:
    if isinstance(model_usage, dict) and model_usage:
        # One entry per model; the main model is the one that wrote the most.
        def out(name: str) -> int:
            entry = model_usage[name]
            return (_int(entry.get("outputTokens")) or 0) if isinstance(entry, dict) else 0

        return max(model_usage, key=out)
    return None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _last_line(text: str) -> str:
    lines: Sequence[str] = [line for line in text.strip().splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""
