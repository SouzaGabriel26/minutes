"""`minutes summarize`: the summarizer, the job over a meeting folder and the CLI,
on hand-made meetings and a fake LLM (never the real `claude`)."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.cli import app
from minutes.formats.summary_json import summary_json_schema
from minutes.ports.llm import LLMError, LLMRequest, LLMResponse
from minutes.ports.summarizer import Summarizer, SummaryError
from minutes.rag.enrich_cli import NotReadyError
from minutes.summary import cli as summary_cli
from minutes.summary.summarizer import LLMSummarizer, summarize_meeting, summary_input

TRANSCRIPT = (
    "# Transcript — Sync\n\nStarted: 2026-11-05T17:00:00Z\n\n"
    "**[00:00:01] You:** Can you ship it on Friday?\n\n"
    "**[00:00:05] Them (Speaker 1):** Yes, I'll finish the tests by Thursday.\n"
)
NOTES = "# Notes — Sync\n\n- [00:00:03] ship date\n"


def answer(**changes: object) -> str:
    """A valid structured answer for TRANSCRIPT and NOTES."""
    data: dict[str, object] = {
        "title": "Sync",
        "language": "en",
        "speakers": [{"label": "Them (Speaker 1)", "name": None, "role": None, "evidence": None}],
        "tldr": "Ships Friday.",
        "highlights": [
            {
                "note": "ship date",
                "heading": "Ship date",
                "text": "Friday, tests by Thursday.",
                "evidence": {"at": "00:00:01", "quote": "ship it on Friday"},
            }
        ],
        "other_topics": [],
        "action_items": [
            {
                "owner": "Them (Speaker 1)",
                "task": "Finish the tests",
                "due": "Thursday",
                "evidence": {"at": "00:00:05", "quote": "I'll finish the tests"},
            }
        ],
    }
    data.update(changes)
    return json.dumps(data)


MARKDOWN = (
    "# Sync\n\n## TL;DR\nShips Friday.\n\n## My highlights\n\n"
    "### Ship date\nFriday, tests by Thursday.\n\n"
    "## Action items\n- [ ] Them (Speaker 1) — Finish the tests (Thursday)\n"
)
INVENTED = {
    "owner": "Me",
    "task": "Book a room",
    "due": None,
    "evidence": {"at": "00:00:05", "quote": "I'll book a room"},
}


class FakeLLM:
    """Answers with `texts` in turn, the last one again once they run out."""

    def __init__(self, *texts: str) -> None:
        self.texts = list(texts) or [answer()]
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        text = self.texts[min(len(self.requests), len(self.texts)) - 1]
        return LLMResponse(text=text, model="m", latency_ms=1)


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


def test_input_starts_with_the_meeting_context_when_known() -> None:
    text = summary_input("T", "N\n", ["Ana", "Bruno"], {"Them (Speaker 2)": "Caio"})
    assert text == (
        "# Meeting context\n\nAttendees: Ana, Bruno\nNamed by me: Them (Speaker 2) = Caio\n\nN\n\nT"
    )


def test_sends_the_prompt_as_system_and_the_meeting_as_the_message() -> None:
    llm = FakeLLM()
    summarizer: Summarizer = LLMSummarizer(llm, "the prompt")
    summary = summarizer.summarize(TRANSCRIPT, NOTES)
    request = llm.requests[0]
    assert (request.system, request.purpose) == ("the prompt", "summary")
    assert request.json_schema == summary_json_schema()
    assert request.prompt == f"{NOTES}\n{TRANSCRIPT}"
    assert len(llm.requests) == 1
    assert summary.markdown == MARKDOWN
    assert summary.model == "m"
    assert summary.structured is not None
    assert summary.structured.action_items[0].owner == "Them (Speaker 1)"


def test_a_failed_quote_is_sent_back_once_with_the_problem() -> None:
    llm = FakeLLM(answer(action_items=[INVENTED]), answer())
    summary = LLMSummarizer(llm, "p").summarize(TRANSCRIPT, NOTES)
    retry = llm.requests[1]
    assert retry.purpose == "summary-correction"
    assert retry.prompt.startswith(f"{NOTES}\n{TRANSCRIPT}")
    assert "'Book a room'" in retry.prompt and "I'll book a room" in retry.prompt
    assert summary.markdown == MARKDOWN


def test_an_item_still_unsupported_is_dropped_and_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO")
    bad = answer(action_items=[*json.loads(answer())["action_items"], INVENTED])
    llm = FakeLLM(bad)
    summary = LLMSummarizer(llm, "p").summarize(TRANSCRIPT, NOTES)
    assert len(llm.requests) == 2
    assert summary.markdown == MARKDOWN
    assert "summary quotes attempt=1 found=2 total=3" in caplog.text
    assert "dropped unsupported item: action item Me — 'Book a room'" in caplog.text
    assert summary.dropped == (
        "action item Me — 'Book a room': quote \"I'll book a room\" is not in a transcript "
        "line near 00:00:05",
    )


def test_a_worse_correction_does_not_replace_the_first_answer() -> None:
    first = answer(action_items=[INVENTED, *json.loads(answer())["action_items"]])
    worse = answer(action_items=[INVENTED, INVENTED], highlights=[])
    summary = LLMSummarizer(FakeLLM(first, worse), "p").summarize(TRANSCRIPT, NOTES)
    assert summary.markdown == MARKDOWN


def test_an_answer_off_the_schema_is_retried() -> None:
    llm = FakeLLM("not json", answer())
    assert LLMSummarizer(llm, "p").summarize(TRANSCRIPT, NOTES).markdown == MARKDOWN
    assert "does not follow the JSON Schema" in llm.requests[1].prompt


def test_no_valid_answer_is_an_error() -> None:
    with pytest.raises(SummaryError, match="no valid summary after 2 attempts"):
        LLMSummarizer(FakeLLM("{}"), "p").summarize(TRANSCRIPT, None)


def test_a_failed_correction_keeps_the_first_answer() -> None:
    class FailsSecond(FakeLLM):
        def complete(self, request: LLMRequest) -> LLMResponse:
            if self.requests:
                raise LLMError("timed out")
            return super().complete(request)

    llm = FailsSecond(answer(action_items=[INVENTED]))
    summary = LLMSummarizer(llm, "p").summarize(TRANSCRIPT, NOTES)
    assert summary.structured is not None and summary.structured.action_items == ()


def test_llm_failure_becomes_summary_error() -> None:
    with pytest.raises(SummaryError, match="Not logged in"):
        LLMSummarizer(FailingLLM(), "p").summarize(TRANSCRIPT, None)


def test_a_malformed_transcript_is_an_error_before_any_call() -> None:
    llm = FakeLLM()
    with pytest.raises(SummaryError, match="cannot read the transcript"):
        LLMSummarizer(llm, "p").summarize("garbage\n", None)
    assert llm.requests == []


# --- the job ---


def test_summarizes_and_saves_with_status_lines(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path, {"transcript.md": TRANSCRIPT, "notes.md": NOTES})
    llm = FakeLLM()
    statuses: list[str] = []
    summarize_meeting(
        LocalFolderRepository(tmp_path), folder.name, LLMSummarizer(llm, "p"), statuses.append
    )
    assert statuses == ["Summarizing with Claude"]
    assert (folder / "summary.md").read_text(encoding="utf-8") == MARKDOWN
    assert json.loads((folder / "summary.json").read_text(encoding="utf-8"))["schema_version"] == 1
    # The files the app wrote reach the LLM as they are.
    assert llm.requests[0].prompt == f"{NOTES}\n{TRANSCRIPT}"


def test_writes_speaker_names_with_the_attendees_and_the_user_s_names(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path, {"transcript.md": TRANSCRIPT, "notes.md": NOTES})
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    meta["attendees"] = ["Ana", "Bruno Costa", "Caio"]
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    named = {
        "label": "Them (Speaker 1)",
        "name": "Bruno",
        "role": None,
        "evidence": {"at": "00:00:05", "quote": "I'll finish the tests"},
        "confidence": "medium",
    }
    llm = FakeLLM(answer(speakers=[named]))
    repo = LocalFolderRepository(tmp_path)
    summarize_meeting(repo, folder.name, LLMSummarizer(llm, "p"), lambda _: None)
    assert llm.requests[0].prompt.startswith("# Meeting context\n\nAttendees: Ana, Bruno Costa")
    (bruno,) = repo.load_speaker_names(folder.name)
    assert (bruno.name, bruno.source, bruno.shown) == ("Bruno Costa", "inferred", True)

    # The user renames the label: the next summary keeps it and tells the LLM.
    repo.save_speaker_names(folder.name, (replace(bruno, name="Bruno C.", source="user"),))
    summarize_meeting(repo, folder.name, LLMSummarizer(llm, "p"), lambda _: None)
    assert "Named by me: Them (Speaker 1) = Bruno C." in llm.requests[-1].prompt
    (kept,) = repo.load_speaker_names(folder.name)
    assert (kept.name, kept.source) == ("Bruno C.", "user")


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
    # What comes after the summary has its own tests (test_enrich.py).
    monkeypatch.setattr(summary_cli, "make_ready", lambda folder, model: None)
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


def test_cli_keeps_the_summary_when_the_rest_fails(
    tmp_path: Path, fake_claude: FakeLLM, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(folder: Path, model: str) -> None:
        raise NotReadyError(f"no\nmodel {model}")

    monkeypatch.setattr(summary_cli, "make_ready", broken)
    folder = make_meeting(tmp_path, {"transcript.md": TRANSCRIPT})
    # The index is made with the model the other commands use.
    env = {"MINUTES_EMBEDDING_MODEL": "qwen"}
    result = CliRunner().invoke(app, ["summarize", str(folder)], env=env)
    assert result.exit_code == 1 and (folder / "summary.md").exists()
    last = result.output.splitlines()[-1]
    assert "the summary is saved" in last and last.endswith("no model qwen")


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


def test_a_speaker_named_in_the_notes_keeps_the_name() -> None:
    speakers = [
        {
            "label": "Them (Speaker 1)",
            "name": "Ana",
            "role": None,
            "evidence": {"at": "00:00:03", "quote": "Ana ships"},
        }
    ]
    notes = "# Notes — Sync\n\n- [00:00:03] Ana ships Friday\n"
    llm = FakeLLM(answer(speakers=speakers))
    summary = LLMSummarizer(llm, "p").summarize(TRANSCRIPT, notes)
    assert len(llm.requests) == 1
    assert summary.markdown.endswith("- [ ] Ana — Finish the tests (Thursday)\n")
    # Without the note, the name has nothing to stand on.
    unnamed = LLMSummarizer(FakeLLM(answer(speakers=speakers)), "p").summarize(TRANSCRIPT, NOTES)
    assert unnamed.markdown.endswith("- [ ] Them (Speaker 1) — Finish the tests (Thursday)\n")
