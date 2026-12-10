import json
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import sample_draft
from minutes.cli import app
from minutes.domain.script import MeetingScript
from minutes.fixtures import cli as fixtures_cli
from minutes.fixtures.cases import case_by_id
from minutes.formats.script_json import decode_script, encode_script
from minutes.ports.llm import LLMRequest, LLMResponse

runner = CliRunner()


def test_check_reports_a_bad_script(tmp_path: Path, script: MeetingScript) -> None:
    (tmp_path / "sample-pt").mkdir()
    (tmp_path / "sample-pt" / "script.json").write_text(encode_script(script), encoding="utf-8")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "script.json").write_text(encode_script(script), encoding="utf-8")
    result = runner.invoke(app, ["fixtures", "check", "--dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "ok   sample-pt" in result.output
    assert "FAIL other" in result.output
    assert "does not match its folder" in result.output


def test_check_rejects_rendered_turn_times(tmp_path: Path, script: MeetingScript) -> None:
    timed = replace(script, turns=(replace(script.turns[0], start_ms=0, end_ms=900),))
    (tmp_path / "sample-pt").mkdir()
    (tmp_path / "sample-pt" / "script.json").write_text(encode_script(timed), encoding="utf-8")
    result = runner.invoke(app, ["fixtures", "check", "--dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "turn t1 has times" in result.output


class FakeLLM:
    def __init__(self, answer: str) -> None:
        self.answer = answer

    def complete(self, request: LLMRequest) -> LLMResponse:
        return LLMResponse(text=self.answer, model="fake", latency_ms=0)


def test_generate_writes_script_and_skips_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = case_by_id("one-on-one-pt")
    draft = sample_draft()
    # Stretch the tiny sample to fit the case's minimums.
    filler = [
        {"id": f"t{i}", "speaker": ("ana", "bruno")[i % 2], "text": "Certo."}
        for i in range(4, case.turns[0] + 1)
    ]
    draft["turns"] += filler
    draft["decisions"] *= case.min_decisions
    draft["action_items"] *= case.min_action_items
    monkeypatch.setattr(fixtures_cli, "ClaudeCLI", lambda model: FakeLLM(json.dumps(draft)))

    args = ["fixtures", "generate", case.id, "--dir", str(tmp_path)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    path = tmp_path / case.id / "script.json"
    assert decode_script(path.read_text(encoding="utf-8")).id == case.id
    assert not list(tmp_path.rglob("*.tmp"))

    again = runner.invoke(app, args)
    assert "skip one-on-one-pt" in again.output


def test_generate_rejects_unknown_case(tmp_path: Path) -> None:
    result = runner.invoke(app, ["fixtures", "generate", "nope", "--dir", str(tmp_path)])
    assert result.exit_code != 0
    assert "unknown case" in result.output
