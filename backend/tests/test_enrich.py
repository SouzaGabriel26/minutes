"""`minutes enrich`: finds a summarized meeting's type and updates the search index."""

import shutil
from collections.abc import Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chat_fakes import LIBRARY, LetterEmbedder, TypingLLM
from minutes.adapters.local_folder import TYPE, LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.cli import app
from minutes.domain.meeting_type import MeetingType
from minutes.ports.embedder import Document, EmbedderError
from minutes.rag import enrich_cli

KICKOFF = "2026-09-28-kickoff"
RENATA = "2026-10-02-one-on-one-renata"
NO_SUMMARY = "2026-10-29-harbor-sync"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for meeting in (KICKOFF, RENATA, NO_SUMMARY):
        shutil.copytree(LIBRARY / meeting, tmp_path / meeting, ignore=lambda *_: {TYPE})
    return tmp_path


@pytest.fixture
def embedder(monkeypatch: pytest.MonkeyPatch) -> None:
    class Fake(LetterEmbedder):
        def __enter__(self) -> "Fake":
            return self

        def __exit__(self, *_: object) -> None: ...

    monkeypatch.setattr("minutes.rag.cli.LlamaServer", lambda model: Fake())
    # The real handler would stay on for the rest of the test run.
    monkeypatch.setattr("minutes.rag.cli.signal.signal", lambda *_: None)


def searchable(root: Path) -> set[str]:
    with SqliteIndex.open(root / INDEX_NAME, "fake") as index:
        return {m for m, known in index.meetings().items() if known.chunks is not None}


@pytest.mark.usefixtures("embedder")
def test_the_job_leaves_the_meeting_searchable(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(enrich_cli, "type_llm", lambda model: TypingLLM())
    result = CliRunner().invoke(app, ["enrich", str(root / KICKOFF)])
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0] == "STATUS Finding the meeting type with Claude"
    assert lines[-1] == "STATUS Done"
    assert KICKOFF in searchable(root) and (root / KICKOFF / TYPE).exists()


@pytest.mark.usefixtures("embedder")
def test_without_the_llm_the_meeting_is_still_searchable_and_the_job_fails(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(enrich_cli, "type_llm", lambda model: TypingLLM(None))
    result = CliRunner().invoke(app, ["enrich", str(root / KICKOFF)])
    assert result.exit_code == 1 and "not signed in" in result.output.splitlines()[-1]
    assert KICKOFF in searchable(root)


@pytest.mark.usefixtures("embedder")
def test_trying_again_after_the_index_failed_costs_no_call(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = TypingLLM()
    monkeypatch.setattr(enrich_cli, "type_llm", lambda model: llm)

    def broken(*_: object, **__: object) -> None:
        raise EmbedderError("no model")

    with monkeypatch.context() as patched:
        patched.setattr(enrich_cli, "refresh_index", broken)
        failed = CliRunner().invoke(app, ["enrich", str(root / KICKOFF)])
    assert failed.exit_code == 1 and failed.output.splitlines()[-1].endswith("no model")
    assert CliRunner().invoke(app, ["enrich", str(root / KICKOFF)]).exit_code == 0
    assert len(llm.requests) == 1


@pytest.mark.usefixtures("embedder")
def test_the_job_says_why_a_meeting_is_not_ready(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(enrich_cli, "type_llm", lambda model: TypingLLM())
    shutil.copy(root / RENATA / "transcript.md", root / KICKOFF / "transcript.md")
    LocalFolderRepository(root).save_type(NO_SUMMARY, MeetingType("sync", "user"))
    for folder, reason in (
        (KICKOFF, "summarize it again"),
        (NO_SUMMARY, "summarize it first"),
        ("nope", "is not a meeting folder"),
    ):
        result = CliRunner().invoke(app, ["enrich", str(root / folder)])
        assert result.exit_code == 1 and reason in result.output.splitlines()[-1]


@pytest.mark.usefixtures("embedder")
def test_the_meeting_asked_for_is_indexed_first(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both are new to the index, and it breaks at the second.
    monkeypatch.setattr(enrich_cli, "type_llm", lambda model: TypingLLM())
    embed, calls = LetterEmbedder.embed_documents, []

    def once(self: LetterEmbedder, documents: Sequence[Document]) -> list[list[float]]:
        calls.append(documents)
        if len(calls) > 1:
            raise EmbedderError("broken")
        return embed(self, documents)

    monkeypatch.setattr(LetterEmbedder, "embed_documents", once)
    assert CliRunner().invoke(app, ["enrich", str(root / KICKOFF)]).exit_code == 1
    assert searchable(root) == {KICKOFF}


@pytest.mark.usefixtures("embedder")
def test_a_wrong_model_fails_before_any_call(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    llm = TypingLLM()
    monkeypatch.setattr(enrich_cli, "type_llm", lambda model: llm)
    result = CliRunner().invoke(app, ["enrich", str(root / KICKOFF), "--model", "typo"])
    assert result.exit_code == 1 and "'typo'" in result.output.splitlines()[-1]
    assert llm.requests == []


@pytest.mark.usefixtures("embedder")
def test_a_summarized_meeting_with_no_speech_does_not_fail(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(enrich_cli, "type_llm", lambda model: TypingLLM())
    (root / KICKOFF / "summary.json").unlink()
    transcript = root / KICKOFF / "transcript.md"
    header = transcript.read_text(encoding="utf-8").split("**[")[0]
    transcript.write_text(header, encoding="utf-8")
    result = CliRunner().invoke(app, ["enrich", str(root / KICKOFF)])
    assert result.exit_code == 0, result.output
