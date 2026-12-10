import json
import subprocess
from typing import Any

import pytest

from minutes.adapters.claude_cli import ClaudeCLI, parse_envelope
from minutes.ports.llm import LLMError, LLMRequest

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


def test_error_envelope_raises_with_its_message() -> None:
    env = {"is_error": True, "result": "Not logged in · Please run /login"}
    with pytest.raises(LLMError, match="Not logged in"):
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
    llm = ClaudeCLI(model="sonnet", run=run)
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

    with pytest.raises(LLMError, match="not found"):
        ClaudeCLI(run=run).complete(LLMRequest(prompt="p"))


def test_timeout_raises_llm_error() -> None:
    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd, 1)

    with pytest.raises(LLMError, match="timed out"):
        ClaudeCLI(run=run, timeout_s=1).complete(LLMRequest(prompt="p"))
