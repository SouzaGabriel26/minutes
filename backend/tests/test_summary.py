"""`minutes summarize`: the summarizer, the job over a meeting folder and the CLI,
on hand-made meetings and a fake LLM (never the real `claude`)."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.cli import app
from minutes.ports.llm import LLMError, LLMRequest, LLMResponse
from minutes.ports.summarizer import Summarizer, SummaryError
from minutes.summary import cli as summary_cli
from minutes.summary.summarizer import LLMSummarizer, summarize_meeting, summary_input

TRANSCRIPT = (
    "# Transcript — Sync\n\nStarted: 2026-11-05T17:00:00Z\n\n"
    "**[00:00:01] You:** Can you ship it on Friday?\n\n"
    "**[00:00:05] Them (Speaker 1):** Yes, I'll finish the tests by Thursday.\n"
)
NOTES = "# Notes — Sync\n\n- [00:00:03] ship date\n"


class FakeLLM:
    def __init__(self, text: str = "# Sync\n\n## TL;DR\nShips Friday.") -> None:
        self.text = text
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return LLMResponse(text=self.text, model="m", latency_ms=1)


class FailingLLM:
    def complete(self, request: LLMRequest) -> LLMResponse:
        raise LLMError("claude -p failed: Not logged in")


def make_meeting(root: Path, files: dict[str, str]) -> Path:
    folder = root / "2026-11-05 17-00 Sync"
    folder.mkdir(parents=True)
    meta = {"title": "Sync", "startedAt": "2026-11-05T17:00:00Z", "language": "en"}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    return folder


# --- the summarizer ---


def test_input_is_notes_then_transcript_like_the_script() -> None:
    assert summary_input("T", "N\n") == "N\n\nT"
    assert summary_input("T", None) == "\nT"


def test_sends_the_prompt_as_system_and_the_meeting_as_the_message() -> None:
    llm = FakeLLM()
    summarizer: Summarizer = LLMSummarizer(llm, "the prompt")
    summary = summarizer.summarize(TRANSCRIPT, NOTES)
    request = llm.requests[0]
    assert (request.system, request.purpose, request.json_schema) == ("the prompt", "summary", None)
    assert request.prompt == f"{NOTES}\n{TRANSCRIPT}"
    assert summary.markdown == "# Sync\n\n## TL;DR\nShips Friday.\n"


def test_llm_failure_becomes_summary_error() -> None:
    with pytest.raises(SummaryError, match="Not logged in"):
        LLMSummarizer(FailingLLM(), "p").summarize(TRANSCRIPT, None)


def test_empty_answer_is_an_error() -> None:
    with pytest.raises(SummaryError, match="empty"):
        LLMSummarizer(FakeLLM("  \n"), "p").summarize(TRANSCRIPT, None)


# --- the job ---


def test_summarizes_and_saves_with_status_lines(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path, {"transcript.md": TRANSCRIPT, "notes.md": NOTES})
    llm = FakeLLM()
    statuses: list[str] = []
    summarize_meeting(
        LocalFolderRepository(tmp_path), folder.name, LLMSummarizer(llm, "p"), statuses.append
    )
    assert statuses == ["Summarizing with Claude", "Done"]
    assert (folder / "summary.md").read_text(encoding="utf-8") == llm.text + "\n"
    # The files the app wrote reach the LLM as they are.
    assert llm.requests[0].prompt == f"{NOTES}\n{TRANSCRIPT}"


def test_no_transcript_fails_before_calling_the_llm(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path, {"notes.md": NOTES})
    llm = FakeLLM()
    with pytest.raises(SummaryError, match="transcribe first"):
        summarize_meeting(
            LocalFolderRepository(tmp_path), folder.name, LLMSummarizer(llm, "p"), print
        )
    assert llm.requests == []


def test_a_failed_call_keeps_the_previous_summary(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path, {"transcript.md": TRANSCRIPT, "summary.md": "old\n"})
    with pytest.raises(SummaryError):
        summarize_meeting(
            LocalFolderRepository(tmp_path), folder.name, LLMSummarizer(FailingLLM(), "p"), print
        )
    assert (folder / "summary.md").read_text(encoding="utf-8") == "old\n"
    assert sorted(p.name for p in folder.iterdir()) == ["meta.json", "summary.md", "transcript.md"]


# --- the CLI ---


@pytest.fixture
def fake_claude(monkeypatch: pytest.MonkeyPatch) -> FakeLLM:
    llm = FakeLLM()
    monkeypatch.setattr(summary_cli, "ClaudeCLI", lambda model=None: llm)
    return llm


def test_cli_follows_the_job_contract(tmp_path: Path, fake_claude: FakeLLM) -> None:
    folder = make_meeting(tmp_path, {"transcript.md": TRANSCRIPT})
    prompt = tmp_path / "prompt.md"
    prompt.write_text("the prompt", encoding="utf-8")
    result = CliRunner().invoke(app, ["summarize", str(folder), "--prompt", str(prompt)])
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == ["STATUS Summarizing with Claude", "STATUS Done"]
    assert fake_claude.requests[0].system == "the prompt"
    assert (folder / "summary.md").exists()


def test_cli_uses_the_scripts_prompt_by_default(tmp_path: Path, fake_claude: FakeLLM) -> None:
    folder = make_meeting(tmp_path, {"transcript.md": TRANSCRIPT})
    assert CliRunner().invoke(app, ["summarize", str(folder)]).exit_code == 0
    prompt = summary_cli.DEFAULT_PROMPT.read_text(encoding="utf-8")
    assert fake_claude.requests[0].system == prompt


@pytest.mark.parametrize(
    ("files", "error"),
    [
        ({}, "No transcript.md yet — transcribe first"),
        ({"transcript.md": "garbage\n"}, "transcript.md must start with"),
    ],
)
def test_cli_error_is_the_last_line_and_exit_is_non_zero(
    tmp_path: Path, fake_claude: FakeLLM, files: dict[str, str], error: str
) -> None:
    folder = make_meeting(tmp_path, files)
    result = CliRunner().invoke(app, ["summarize", str(folder)])
    assert result.exit_code == 1
    assert error in result.output.strip().splitlines()[-1]


def test_cli_rejects_a_folder_without_meta_json(tmp_path: Path, fake_claude: FakeLLM) -> None:
    result = CliRunner().invoke(app, ["summarize", str(tmp_path / "nope")])
    assert result.exit_code == 1
    assert "not a meeting folder" in result.output
