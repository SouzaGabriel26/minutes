import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.claude_cli import ClaudeCLI, find_executable, parse_envelope
from minutes.ports.llm import LLMCancelled, LLMError, LLMRequest

ENVELOPE = {
    "type": "result",
    "is_error": False,
    "result": "hello",
    "total_cost_usd": 0.0123,
    "usage": {
        "input_tokens": 10,
        "cache_creation_input_tokens": 100,
        "cache_read_input_tokens": 1000,
        "output_tokens": 42,
    },
    "modelUsage": {
        "claude-haiku-5-5": {"outputTokens": 3},
        "claude-sonnet-5-5": {"outputTokens": 42},
    },
}


def test_parse_text_result_and_usage() -> None:
    r = parse_envelope(json.dumps(ENVELOPE), "", 0, latency_ms=1500)
    assert r.text == "hello"
    assert r.model == "claude-sonnet-5-5"  # the model that wrote the most
    assert r.input_tokens == 1110
    assert r.output_tokens == 42
    assert r.cost_usd == pytest.approx(0.0123)
    assert r.latency_ms == 1500


def test_structured_output_wins_over_result() -> None:
    env = ENVELOPE | {"result": "", "structured_output": {"title": "Reunião"}}
    r = parse_envelope(json.dumps(env), "", 0, latency_ms=1)
    assert json.loads(r.text) == {"title": "Reunião"}


def test_missing_usage_is_none() -> None:
    r = parse_envelope(json.dumps({"is_error": False, "result": "x"}), "", 0, latency_ms=1)
    assert (r.model, r.input_tokens, r.output_tokens, r.cost_usd) == (None, None, None, None)


@pytest.mark.parametrize(
    ("result", "message"),
    [
        ("Not logged in · Please run /login", "^Claude Code is not signed in"),
        ("OAuth token revoked · Please run /login", "^Claude Code is not signed in"),
        (
            "You've hit your session limit · resets 3pm",
            "^Claude Code's limit was reached: .* resets 3pm$",
        ),
        (
            "Server is temporarily limiting requests (not your usage limit)",
            "^claude -p failed: Server is temporarily",
        ),
    ],
)
def test_error_envelope_says_what_to_do(result: str, message: str) -> None:
    env = {"is_error": True, "result": result}
    with pytest.raises(LLMError, match=message):
        parse_envelope(json.dumps(env), "", 1, latency_ms=1)


def test_non_json_output_raises_with_stderr() -> None:
    with pytest.raises(LLMError, match="boom"):
        parse_envelope("", "trace\nboom\n", 2, latency_ms=1)


class FakeRun:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, self.stdout, "")


def test_complete_builds_command_and_sends_prompt_on_stdin() -> None:
    run = FakeRun(json.dumps(ENVELOPE))
    llm = ClaudeCLI(model="sonnet", executable="claude", run=run)
    schema = {"type": "object"}
    r = llm.complete(LLMRequest(prompt="the prompt", system="be brief", json_schema=schema))
    assert r.text == "hello"
    cmd, kwargs = run.calls[0]
    assert cmd[:2] == ["claude", "-p"]
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--model") + 1] == "sonnet"
    assert cmd[cmd.index("--system-prompt") + 1] == "be brief"
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == schema
    assert kwargs["input"] == "the prompt"
    assert kwargs["cwd"]  # a scratch folder, never the repo


def test_complete_without_options_omits_their_flags() -> None:
    llm = ClaudeCLI(run=FakeRun(json.dumps(ENVELOPE)))
    cmd = llm.command(LLMRequest(prompt="p"))
    assert not {"--model", "--system-prompt", "--json-schema"} & set(cmd)


def test_missing_executable_raises_llm_error() -> None:
    def run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("claude")

    with pytest.raises(LLMError, match="Claude Code was not found"):
        ClaudeCLI(executable="claude", run=run).complete(LLMRequest(prompt="p"))


def test_timeout_raises_llm_error() -> None:
    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd, 1)

    with pytest.raises(LLMError, match="timed out"):
        ClaudeCLI(run=run, timeout_s=1).complete(LLMRequest(prompt="p"))


def test_logs_each_call_with_its_purpose(caplog: pytest.LogCaptureFixture) -> None:
    llm = ClaudeCLI(run=FakeRun(json.dumps(ENVELOPE)))
    with caplog.at_level("INFO", logger="minutes.adapters.claude_cli"):
        llm.complete(LLMRequest(prompt="p", purpose="summary"))
    line = caplog.messages[-1]
    for part in ("purpose=summary", "model=claude-sonnet-5-5", "output_tokens=42", "latency_ms="):
        assert part in line


def test_logs_a_failed_call_before_raising(caplog: pytest.LogCaptureFixture) -> None:
    def run(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("claude")

    with caplog.at_level("INFO", logger="minutes.adapters.claude_cli"):
        with pytest.raises(LLMError):
            ClaudeCLI(executable="claude", run=run).complete(
                LLMRequest(prompt="p", purpose="judge")
            )
    assert "purpose=judge failed" in caplog.messages[-1]


def test_find_executable_looks_beyond_a_short_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_bin = tmp_path / ".local" / "bin"
    home_bin.mkdir(parents=True)
    claude = home_bin / "claude"
    claude.write_text("#!/bin/sh\n")
    claude.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")  # launchd's PATH, as the app runs jobs
    assert find_executable() == str(claude)


def test_finds_a_claude_installed_after_the_first_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    llm = ClaudeCLI()
    llm.command(LLMRequest(prompt="p"))
    claude = tmp_path / "bin" / "claude"
    claude.parent.mkdir()
    claude.write_text("#!/bin/sh\n")
    claude.chmod(0o755)
    assert llm.command(LLMRequest(prompt="p"))[0] == str(claude)


def test_find_executable_falls_back_to_the_bare_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    assert find_executable("no-such-cli") == "no-such-cli"


# --- streaming, limits and cancel, with a script in place of the CLI ---

FAKE_CLAUDE = """#!/usr/bin/env python3
import json, sys, time
prompt = sys.stdin.read()
def line(value):
    print(json.dumps(value), flush=True)
def piece(text):
    delta = {"type": "text_delta", "text": text}
    line({"type": "stream_event", "event": {"type": "content_block_delta", "delta": delta}})
line({"type": "system", "subtype": "init"})
print("a warning that is not JSON", flush=True)
piece("Olá, ")
if "die" in prompt:
    sys.exit(3)
if "wait" in prompt:
    time.sleep(60)
piece("mundo")
print(json.dumps({"type": "result", "is_error": "fail" in prompt, "result": "Olá,\u2028mundo"
      if "odd" in prompt else "Olá, mundo", "usage": {"output_tokens": 4}}, ensure_ascii=False))
"""


@pytest.fixture
def fake_claude(tmp_path: Path) -> str:
    path = tmp_path / "claude"
    path.write_text(FAKE_CLAUDE)
    path.chmod(0o755)
    return str(path)


def test_stream_gives_each_piece_and_then_the_whole_answer(fake_claude: str) -> None:
    pieces: list[str] = []
    r = ClaudeCLI(executable=fake_claude).stream(LLMRequest(prompt="é" * 200_000), pieces.append)
    assert pieces == ["Olá, ", "mundo"]
    assert (r.text, r.output_tokens) == ("Olá, mundo", 4)


def test_stream_asks_for_the_streamed_format() -> None:
    llm = ClaudeCLI(model="sonnet", effort="low", safe_mode=True)
    cmd = llm.command(LLMRequest(prompt="p"), stream=True)
    assert cmd[cmd.index("--output-format") + 1] == "stream-json"
    assert cmd[cmd.index("--effort") + 1] == "low"
    assert cmd[cmd.index("--tools") + 1] == ""
    assert {"--include-partial-messages", "--verbose", "--safe-mode"} <= set(cmd)
    with pytest.raises(ValueError):
        llm.stream(LLMRequest(prompt="p", json_schema={}), print)


def test_an_error_in_a_stream_is_raised_with_its_message(fake_claude: str) -> None:
    with pytest.raises(LLMError, match="Olá, mundo"):
        ClaudeCLI(executable=fake_claude).stream(LLMRequest(prompt="fail"), lambda _: None)


def test_the_requests_own_limit_stops_the_call(fake_claude: str) -> None:
    started = time.monotonic()
    with pytest.raises(LLMError, match="timed out"):
        ClaudeCLI(executable=fake_claude).complete(LLMRequest(prompt="wait", timeout_s=0.5))
    assert time.monotonic() - started < 10


def test_cancel_from_another_thread_ends_the_process(fake_claude: str) -> None:
    cancel = threading.Event()
    started = time.monotonic()
    with pytest.raises(LLMCancelled):
        # Set once the first piece is here, so the process is running.
        ClaudeCLI(executable=fake_claude).stream(
            LLMRequest(prompt="wait", cancel=cancel), lambda _: cancel.set()
        )
    assert time.monotonic() - started < 10


def test_an_error_in_the_caller_ends_the_process(fake_claude: str) -> None:
    def fail(_: str) -> None:
        raise RuntimeError("the client left")

    started = time.monotonic()
    with pytest.raises(RuntimeError, match="the client left"):
        ClaudeCLI(executable=fake_claude).stream(LLMRequest(prompt="wait"), fail)
    assert time.monotonic() - started < 10


def test_a_line_separator_in_the_answer_does_not_cut_it(fake_claude: str) -> None:
    r = ClaudeCLI(executable=fake_claude).stream(LLMRequest(prompt="odd"), lambda _: None)
    assert r.text == "Olá,\u2028mundo"


def test_a_stream_that_dies_does_not_show_its_json(fake_claude: str) -> None:
    with pytest.raises(LLMError) as error:
        ClaudeCLI(executable=fake_claude).stream(LLMRequest(prompt="die"), lambda _: None)
    assert "{" not in str(error.value)
