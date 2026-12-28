"""`LLMProvider` backed by the `claude` CLI (`claude -p`), the same tool
`scripts/summarize.sh` used, so calls run on the user's logged-in Claude account.

`--output-format json` wraps the answer in an envelope with usage and cost:
`{"result": str, "is_error": bool, "usage": {...}, "total_cost_usd": float,
"modelUsage": {"<model>": {...}}, "structured_output": ...}`. With `--json-schema`
the validated object arrives in `structured_output` (older builds put it in
`result` as text), so both are read.

`stream` asks for `stream-json` instead: one JSON object per line, with the text in
`stream_event` lines as it is written and the same envelope as the last line.
"""

import json
import logging
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

from minutes.ports.llm import LLMCancelled, LLMError, LLMRequest, LLMResponse

log = logging.getLogger(__name__)

# A fixture script is a few thousand output tokens; long answers take minutes.
DEFAULT_TIMEOUT_S = 600

# Where Claude Code's installers put `claude`. The app starts jobs with launchd's
# short PATH, which has none of these, as summarize.sh did.
EXTRA_PATH = ("/opt/homebrew/bin", "/usr/local/bin", "~/.local/bin")

NOT_INSTALLED = (
    "Claude Code was not found. Install it from https://claude.com/claude-code, run claude in "
    "Terminal to sign in, then try again"
)
NOT_SIGNED_IN = "Claude Code is not signed in. Run claude in Terminal, sign in, then try again"
# How the CLI words them (2.1.358): "Not logged in · Please run /login", "Login expired · ...",
# "OAuth token revoked · ...", and "You've hit your session limit · resets 3pm".
_SIGNED_OUT = re.compile(r"\brun /login\b|\binvalid api key\b", re.I)
_LIMIT = re.compile(
    r"\bhit your\b.*\blimit\b|\busage limit reached\b|\bout of (?:extra )?usage\b", re.I
)

Runner = Callable[..., subprocess.CompletedProcess[str]]

# How often a running call looks at its deadline and at `cancel`.
POLL_S = 0.05
# How long a stopped `claude` has to end by itself before it is killed.
STOP_S = 2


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
        run: Runner | None = None,  # injected so tests never start the real CLI
        effort: str | None = None,  # default: the CLI's own
        # Skips the user's hooks, plugins and CLAUDE.md, which cost time and add text to
        # each call.
        safe_mode: bool = False,
    ) -> None:
        self._model = model
        self._executable = executable
        self._timeout_s = timeout_s
        self._run = run or run_process
        self._effort = effort
        self._safe_mode = safe_mode

    def command(self, request: LLMRequest, stream: bool = False) -> list[str]:
        # No tools and no MCP servers: this is a plain completion, not an agent.
        # Session persistence off so fixture runs don't fill the user's history.
        cmd = [
            # Looked for each time: the chat's server outlives an install.
            self._executable or find_executable(),
            "-p",
            "--output-format",
            *(["stream-json", "--verbose", "--include-partial-messages"] if stream else ["json"]),
            "--tools",
            "",
            "--strict-mcp-config",
            "--no-session-persistence",
        ]
        if self._safe_mode:
            cmd += ["--safe-mode"]
        if self._model:
            cmd += ["--model", self._model]
        if self._effort:
            cmd += ["--effort", self._effort]
        if request.system is not None:
            cmd += ["--system-prompt", request.system]
        if request.json_schema is not None:
            cmd += ["--json-schema", json.dumps(request.json_schema)]
        return cmd

    def complete(self, request: LLMRequest) -> LLMResponse:
        return self._logged(request, self.command(request), None)

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        if request.json_schema is not None:
            raise ValueError("a structured answer is not streamed: use complete")

        def on_line(line: str) -> None:
            text = streamed_text(line)
            if text:
                on_text(text)

        return self._logged(request, self.command(request, stream=True), on_line)

    def _logged(
        self, request: LLMRequest, command: list[str], on_line: Callable[[str], None] | None
    ) -> LLMResponse:
        started = time.monotonic()
        try:
            response = self._call(request, command, on_line, started)
        except (LLMError, LLMCancelled) as e:
            log.warning(
                "llm call purpose=%s %s latency_ms=%d error=%s",
                request.purpose,
                "cancelled" if isinstance(e, LLMCancelled) else "failed",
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

    def _call(
        self,
        request: LLMRequest,
        command: list[str],
        on_line: Callable[[str], None] | None,
        started: float,
    ) -> LLMResponse:
        timeout_s = self._timeout_s
        if request.timeout_s is not None:
            timeout_s = min(timeout_s, request.timeout_s)
        # A neutral working directory keeps the repo's CLAUDE.md out of the context.
        # (--bare would skip it too, but it also ignores the OAuth login.)
        with tempfile.TemporaryDirectory(prefix="minutes-llm-") as cwd:
            try:
                proc = self._run(
                    command,
                    input=request.prompt,
                    timeout=timeout_s,
                    cwd=cwd,
                    cancel=request.cancel,
                    on_line=on_line,
                )
            except FileNotFoundError as e:
                raise LLMError(NOT_INSTALLED) from e
            except subprocess.TimeoutExpired as e:
                raise LLMError(f"claude -p timed out after {timeout_s:.0f} s") from e
        stdout = proc.stdout if on_line is None else _last_result(proc.stdout)
        return parse_envelope(stdout, proc.stderr, proc.returncode, _elapsed_ms(started))


def run_process(
    command: Sequence[str],
    *,
    input: str,
    timeout: float,
    cwd: str,
    cancel: threading.Event | None = None,
    on_line: Callable[[str], None] | None = None,
) -> subprocess.CompletedProcess[str]:
    """`subprocess.run` with captured text that also hands over each output line as it
    comes, and can be stopped from another thread. The process never outlives the call.
    It stays in the caller's process group, which is what the app cancels a job by."""
    deadline = time.monotonic() + timeout
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",  # one odd byte must not lose the whole answer
        cwd=cwd,
    )
    # A thread per pipe, so that none fills up while another is being served.
    lines: queue.Queue[str | None] = queue.Queue()
    errors: list[str] = []

    def write() -> None:
        assert process.stdin is not None
        try:
            with process.stdin as pipe:
                pipe.write(input)
        except OSError:
            pass  # it ended without reading: its own error says why

    def read() -> None:
        assert process.stdout is not None
        try:
            for line in process.stdout:
                lines.put(line)
        finally:
            lines.put(None)

    def read_errors() -> None:
        assert process.stderr is not None
        errors.append(process.stderr.read())

    threads = [threading.Thread(target=t, daemon=True) for t in (write, read, read_errors)]
    for thread in threads:
        thread.start()
    output: list[str] = []
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise LLMCancelled("cancelled")
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(command, timeout)
            try:
                line = lines.get(timeout=POLL_S)
            except queue.Empty:
                continue
            if line is None:
                break
            output.append(line)
            if on_line is not None:
                on_line(line)
        process.wait(timeout=max(STOP_S, deadline - time.monotonic()))
    finally:
        # Here on an error or a cancel too, also one raised by `on_line`.
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=STOP_S)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        for thread in threads:
            thread.join(timeout=STOP_S)
    return subprocess.CompletedProcess(
        command, process.returncode, "".join(output), "".join(errors)
    )


def streamed_text(line: str) -> str:
    """The piece of the answer a `stream-json` line carries, if any."""
    try:
        message = json.loads(line)
        if message["type"] != "stream_event" or message["event"]["type"] != "content_block_delta":
            return ""
        delta = message["event"]["delta"]
        return str(delta["text"]) if delta["type"] == "text_delta" else ""
    except (ValueError, KeyError, TypeError):
        return ""  # another kind of line, or a warning printed among them


def _last_result(stdout: str) -> str:
    """The envelope among the lines of a stream. When there is none, the lines that are
    not JSON, where an error message would be."""
    other: list[str] = []
    # Not `splitlines`, which also cuts at characters that JSON leaves inside a string.
    for line in reversed(stdout.split("\n")):
        try:
            message = json.loads(line)
        except ValueError:
            other.append(line)
            continue
        if isinstance(message, dict) and message.get("type") == "result":
            return line
    return "\n".join(reversed(other))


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
        raise LLMError(_explained(detail))
    if envelope.get("is_error") or returncode != 0:
        detail = envelope.get("result") or _last_line(stderr) or f"exit code {returncode}"
        raise LLMError(_explained(str(detail)))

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


def _explained(detail: str) -> str:
    """The app shows this as it is, so what the user can fix says how."""
    if _SIGNED_OUT.search(detail):
        return NOT_SIGNED_IN
    if _LIMIT.search(detail):
        return f"Claude Code's limit was reached: {detail}"  # it says when the limit resets
    return f"claude -p failed: {detail}"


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
