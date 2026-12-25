"""The meeting's type and its chunks' contexts: the LLM call, the file and the job."""

import json
import re
import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chat_fakes import LIBRARY, LetterEmbedder
from minutes.adapters.local_folder import ENRICHMENT, LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.cli import app
from minutes.domain.enrichment import Enrichment, MeetingType
from minutes.domain.search import SearchMode
from minutes.domain.speakers import SpeakerName
from minutes.formats.enrichment_json import decode_enrichment, encode_enrichment
from minutes.ports.embedder import EmbedderError
from minutes.ports.llm import LLMError, LLMRequest, LLMResponse
from minutes.rag import enrich_cli
from minutes.rag.enrichment import EnrichmentError, enrich_meeting, types_in_use
from minutes.rag.indexing import read_chunks
from minutes.rag.search import search

KICKOFF = "2026-09-28-kickoff"
RENATA = "2026-10-02-one-on-one-renata"
NO_SUMMARY = "2026-10-29-harbor-sync"


class EnrichingLLM:
    """Gives every chunk of the prompt a context, minus those in `forget` the first time."""

    def __init__(
        self,
        type: str = "kickoff",
        forget: tuple[int, ...] = (),
        before_answer: Callable[[], None] = lambda: None,
    ) -> None:
        self.type, self.forget, self.before_answer = type, forget, before_answer
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        self.before_answer()
        numbers = [int(n) for n in re.findall(r"^## Chunk (\d+)", request.prompt, re.M)]
        left_out = self.forget if len(self.requests) == 1 else ()
        contexts = [
            {"chunk": n, "context": f" About  zyx{n}."} for n in numbers if n not in left_out
        ]
        return LLMResponse(json.dumps({"type": self.type, "contexts": contexts}), "fake", 1)

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        raise AssertionError("not streamed")


class FailingLLM(EnrichingLLM):
    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        raise LLMError("claude -p failed: not signed in")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for meeting in (KICKOFF, RENATA, NO_SUMMARY):
        shutil.copytree(
            LIBRARY / meeting, tmp_path / meeting, ignore=shutil.ignore_patterns(ENRICHMENT)
        )
    return tmp_path


def enrich(root: Path, llm: EnrichingLLM, meeting: str = KICKOFF) -> Enrichment:
    return enrich_meeting(LocalFolderRepository(root), meeting, llm, lambda _: None)


def keys(root: Path, meeting: str = KICKOFF) -> list[str]:
    repo = LocalFolderRepository(root)
    chunks = read_chunks(repo, repo.load(meeting))
    assert chunks is not None
    return [key for key, _ in chunks]


def test_the_file_reads_back_and_refuses_what_it_does_not_know() -> None:
    made = Enrichment(MeetingType("1:1", "user"), {"ab": "Sobre o café."})
    assert decode_enrichment(encode_enrichment(made)) == made
    assert decode_enrichment(encode_enrichment(Enrichment())) == Enrichment()
    with pytest.raises(ValueError):
        decode_enrichment('{"schema_version": 1, "type": null, "contexts": [], "more": 1}')


def test_every_chunk_gets_a_context_and_a_second_run_costs_no_call(root: Path) -> None:
    llm = EnrichingLLM()
    made = enrich(root, llm)
    assert made.type == MeetingType("kickoff", "llm")
    assert list(made.contexts) == keys(root) and made.contexts[keys(root)[0]] == "About zyx1."
    assert LocalFolderRepository(root).load_enrichment(KICKOFF) == made
    assert enrich(root, llm) == made and len(llm.requests) == 1


def test_a_left_out_chunk_is_asked_for_once_more(root: Path) -> None:
    llm = EnrichingLLM(forget=(2,))
    made = enrich(root, llm)
    assert [r.purpose for r in llm.requests] == ["enrichment", "enrichment-correction"]
    assert "left out chunks 2." in llm.requests[1].prompt
    assert set(made.contexts) == set(keys(root))


def test_the_types_in_use_are_offered_and_kept_as_they_are_spelled(root: Path) -> None:
    repo = LocalFolderRepository(root)
    repo.save_enrichment(RENATA, Enrichment(MeetingType("Kick-off", "user")))
    llm = EnrichingLLM("kick off")
    assert enrich(root, llm).type == MeetingType("Kick-off", "llm")
    assert "Types already in use: Kick-off\n" in llm.requests[0].prompt
    assert types_in_use(repo) == ["Kick-off"]


def test_a_type_the_user_set_wins_also_while_the_llm_works(root: Path) -> None:
    repo = LocalFolderRepository(root)
    mine = MeetingType("start", "user")
    made = enrich(
        root,
        EnrichingLLM(before_answer=lambda: repo.save_enrichment(KICKOFF, Enrichment(mine))),
    )
    assert made.type == mine and set(made.contexts) == set(keys(root))


def test_naming_a_voice_keeps_the_contexts_and_editing_a_note_loses_only_its_own(
    root: Path,
) -> None:
    before = keys(root)
    repo = LocalFolderRepository(root)
    label = repo.load_speaker_names(KICKOFF)[0].label
    long_name = "Maximiliana " * 20  # a longer name must not move where the chunks are cut
    repo.save_speaker_names(KICKOFF, (SpeakerName(label, long_name, "user", 1.0, True),))
    assert keys(root) == before
    notes = root / KICKOFF / "notes.md"
    lines = notes.read_text(encoding="utf-8").rstrip().split("\n")
    lines[-1] += " edited"
    notes.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert len(set(before) - set(keys(root))) == 1


def test_no_call_for_a_meeting_without_a_summary_of_its_transcript(root: Path) -> None:
    llm = EnrichingLLM()
    with pytest.raises(EnrichmentError, match="summarize it first"):
        enrich(root, llm, NO_SUMMARY)
    shutil.copy(root / RENATA / "transcript.md", root / KICKOFF / "transcript.md")
    with pytest.raises(EnrichmentError, match="summarize it first"):
        enrich(root, llm)
    assert llm.requests == []


def test_an_answer_that_cannot_be_used_saves_nothing(root: Path) -> None:
    llm = EnrichingLLM(type="")
    with pytest.raises(EnrichmentError):
        enrich(root, llm)
    assert len(llm.requests) == 2 and not (root / KICKOFF / ENRICHMENT).exists()


# --- the job ---


@pytest.fixture
def embedder(monkeypatch: pytest.MonkeyPatch) -> LetterEmbedder:
    class Fake(LetterEmbedder):
        def __enter__(self) -> "Fake":
            return self

        def __exit__(self, *_: object) -> None: ...

    made = Fake()
    monkeypatch.setattr("minutes.rag.cli.LlamaServer", lambda model: made)
    monkeypatch.setattr("minutes.rag.cli.signal.signal", lambda *_: None)
    return made


def found(root: Path, words: str) -> list[str]:
    with SqliteIndex.open(root / INDEX_NAME, "fake") as index:
        return [
            h.chunk.meeting_id
            for h in search(index, LetterEmbedder(), words, mode=SearchMode.WORDS)
        ]


def test_the_job_leaves_the_meeting_searchable_by_its_contexts(
    root: Path, embedder: LetterEmbedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(enrich_cli, "chat_llm", lambda model: EnrichingLLM())
    result = CliRunner().invoke(app, ["enrich", str(root / KICKOFF)])
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0] == "STATUS Preparing for questions with Claude" and lines[-1] == "STATUS Done"
    assert found(root, "zyx1") == [KICKOFF]
    with SqliteIndex.open(root / INDEX_NAME, "fake") as index:
        first = index.read(KICKOFF)[0]
    assert first.context == "About zyx1." and "zyx" not in first.text


def test_without_the_llm_the_meeting_is_still_searchable_and_the_job_fails(
    root: Path, embedder: LetterEmbedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(enrich_cli, "chat_llm", lambda model: FailingLLM())
    result = CliRunner().invoke(app, ["enrich", str(root / KICKOFF)])
    assert result.exit_code == 1 and "not signed in" in result.output.splitlines()[-1]
    assert KICKOFF in found(root, "Harbor")


def test_an_index_that_cannot_be_written_keeps_the_enrichment(
    root: Path, embedder: LetterEmbedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = EnrichingLLM()
    monkeypatch.setattr(enrich_cli, "chat_llm", lambda model: llm)

    def broken(*_: object, **__: object) -> None:
        raise EmbedderError("no model")

    with monkeypatch.context() as patched:
        patched.setattr(enrich_cli, "refresh_index", broken)
        failed = CliRunner().invoke(app, ["enrich", str(root / KICKOFF)])
    assert failed.exit_code == 1 and failed.output.splitlines()[-1].endswith("no model")
    assert CliRunner().invoke(app, ["enrich", str(root / KICKOFF)]).exit_code == 0
    assert len(llm.requests) == 1


def test_a_damaged_enrichment_only_loses_the_contexts(root: Path, embedder: LetterEmbedder) -> None:
    (root / KICKOFF / ENRICHMENT).write_text("{", encoding="utf-8")
    assert CliRunner().invoke(app, ["index", str(root)]).exit_code == 0
    assert KICKOFF in found(root, "Harbor")


def test_the_index_file_holds_no_sentence_of_a_deleted_meeting(
    root: Path, embedder: LetterEmbedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(enrich_cli, "chat_llm", lambda model: EnrichingLLM())
    CliRunner().invoke(app, ["enrich", str(root / KICKOFF)])
    shutil.rmtree(root / KICKOFF)
    CliRunner().invoke(app, ["index", str(root)])
    db = sqlite3.connect(root / INDEX_NAME)
    assert db.execute("SELECT count(*) FROM chunks WHERE context != ''").fetchone() == (0,)
    db.close()
    assert b"zyx1" not in (root / INDEX_NAME).read_bytes()
