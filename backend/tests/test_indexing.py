"""Indexing and searching the dataset's meetings, with a fake embedding model."""

import json
import shutil
import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from typer.testing import CliRunner

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.cli import app
from minutes.domain.chunk import ChunkKind, MeetingChunk
from minutes.domain.search import SearchFilter, SearchHit, SearchMode
from minutes.domain.speakers import SpeakerName
from minutes.ports.embedder import Document, EmbedderError
from minutes.rag.indexing import IndexReport, refresh_index
from minutes.rag.search import join_rankings, search

LIBRARY = Path(__file__).parents[2] / "fixtures" / "library" / "meetings"
KICKOFF = "2026-09-28-kickoff"
RENATA = "2026-10-02-one-on-one-renata"
NO_SUMMARY = "2026-10-29-harbor-sync"


class FakeEmbedder:
    """The vector counts a few letters. `fail_after` texts, it breaks."""

    id = "fake"
    dimensions = 5

    def __init__(self, fail_after: int = 10_000) -> None:
        self.embedded = 0
        self.fail_after = fail_after

    def embed_documents(self, documents: Sequence[Document]) -> list[list[float]]:
        self.embedded += len(documents)
        if self.embedded > self.fail_after:
            raise EmbedderError("broken")
        return [self.embed_query(d.text) for d in documents]

    def embed_query(self, text: str) -> list[float]:
        return [1.0 + text.count(c) for c in "aeiou"]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for meeting in (KICKOFF, RENATA, NO_SUMMARY):
        shutil.copytree(LIBRARY / meeting, tmp_path / meeting)
    return tmp_path


@pytest.fixture
def index(root: Path) -> Iterator[SqliteIndex]:
    with SqliteIndex.create_or_open(root / INDEX_NAME, "fake", 5) as opened:
        yield opened


def refresh(root: Path, index: SqliteIndex, embedder: FakeEmbedder | None = None) -> IndexReport:
    embedder = embedder or FakeEmbedder()
    return refresh_index(LocalFolderRepository(root), index, embedder, lambda _: None)


def meetings_found(index: SqliteIndex) -> set[str]:
    hits = search(index, FakeEmbedder(), "a", mode=SearchMode.VECTOR, limit=1_000)
    return {h.chunk.meeting_id for h in hits}


def edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_only_summarized_meetings_are_indexed_and_only_once(root: Path, index: SqliteIndex) -> None:
    report = refresh(root, index)
    assert set(report.indexed) == {KICKOFF, RENATA} == meetings_found(index)
    assert report.not_summarized == [NO_SUMMARY]
    embedder = FakeEmbedder()
    again = refresh(root, index, embedder)
    assert set(again.unchanged) == {KICKOFF, RENATA} and embedder.embedded == 0


def test_a_deleted_meeting_and_a_deleted_summary_leave_the_index(
    root: Path, index: SqliteIndex
) -> None:
    refresh(root, index)
    shutil.rmtree(root / KICKOFF)
    (root / RENATA / "summary.md").unlink()
    assert set(refresh(root, index).removed) == {KICKOFF, RENATA}
    assert meetings_found(index) == set() and index.meetings() == {}


def test_a_meeting_transcribed_again_is_out_until_it_is_summarized_again(
    root: Path, index: SqliteIndex
) -> None:
    refresh(root, index)
    transcript = root / KICKOFF / "transcript.md"
    before = transcript.read_text(encoding="utf-8")
    # Every quote of the summary still holds: only the hash can tell.
    transcript.write_text(before + "\n**[09:00:00] You:** one more line\n", encoding="utf-8")
    report = refresh(root, index)
    assert report.removed == report.outdated == [KICKOFF]
    assert meetings_found(index) == {RENATA}

    index.close()  # the next run, and one that rebuilds, still know
    for rebuild in (False, True):
        with SqliteIndex.create_or_open(root / INDEX_NAME, "fake", 5, rebuild) as later:
            report = refresh(root, later)
            assert report.outdated == [KICKOFF] and report.removed == []

    summary = root / KICKOFF / "summary.md"
    summary.write_text(summary.read_text(encoding="utf-8") + "\nnew", encoding="utf-8")
    with SqliteIndex.create_or_open(root / INDEX_NAME, "fake", 5) as later:
        assert refresh(root, later).indexed == [KICKOFF]


def test_a_summary_whose_quotes_are_not_in_the_transcript_is_outdated_at_first_sight(
    root: Path, index: SqliteIndex
) -> None:
    shutil.copy(root / RENATA / "transcript.md", root / KICKOFF / "transcript.md")
    report = refresh(root, index)
    assert report.outdated == [KICKOFF] and report.removed == []
    assert meetings_found(index) == {RENATA}


def test_naming_a_voice_refreshes_only_that_meeting(root: Path, index: SqliteIndex) -> None:
    refresh(root, index)
    repo = LocalFolderRepository(root)
    label = repo.load_speaker_names(RENATA)[0].label
    repo.save_speaker_names(RENATA, (SpeakerName(label, "Zuleica", "user", 1.0, True),))
    report = refresh(root, index)
    assert report.indexed == [RENATA] and report.unchanged == [KICKOFF]
    hits = search(index, FakeEmbedder(), "a", SearchFilter(person="Zuleica"))
    assert hits and {h.chunk.meeting_id for h in hits} == {RENATA}


def test_a_free_form_summary_still_makes_its_meeting_searchable(
    root: Path, index: SqliteIndex
) -> None:
    (root / KICKOFF / "summary.json").unlink()
    assert KICKOFF in refresh(root, index).indexed
    where = SearchFilter(meetings=frozenset({KICKOFF}))
    kinds = {h.chunk.kind for h in search(index, FakeEmbedder(), "a", where, limit=1_000)}
    assert kinds == {ChunkKind.SPEECH, ChunkKind.NOTE}


def test_one_unreadable_meeting_does_not_stop_the_others(root: Path, index: SqliteIndex) -> None:
    refresh(root, index)
    (root / KICKOFF / "summary.json").write_text("{", encoding="utf-8")
    edit(root / RENATA / "meta.json", '"title": "', '"title": "New ')
    report = refresh(root, index)
    assert report.indexed == [RENATA] and list(report.unreadable) == [KICKOFF]
    assert meetings_found(index) == {KICKOFF, RENATA}  # what it had stays


def test_a_failure_halfway_keeps_what_was_done(root: Path, index: SqliteIndex) -> None:
    first = next(e.id for e in LocalFolderRepository(root).list_meetings() if e.id != NO_SUMMARY)
    count = FakeEmbedder()
    refresh(root, index, count)
    with SqliteIndex.create_or_open(root / INDEX_NAME, "fake", 5, rebuild=True) as again:
        with pytest.raises(EmbedderError):
            refresh(root, again, FakeEmbedder(fail_after=count.embedded - 1))
        assert meetings_found(again) == {first}
        assert first in refresh(root, again).unchanged


def hit(position: int) -> SearchHit:
    chunk = LocalFolderRepository(LIBRARY).load(KICKOFF).meeting
    made = MeetingChunk(ChunkKind.NOTE, "x", "m", chunk.title, chunk.started_at, (), None, None)
    return SearchHit(made, position, 0.5)


def test_a_chunk_both_rankings_know_beats_the_first_of_only_one() -> None:
    joined = join_rankings([[hit(1), hit(2)], [hit(3), hit(2)]])
    assert [h.position for h in joined] == [2, 1, 3]


def test_the_best_by_meaning_is_not_buried_by_chunks_halfway_down_both_rankings() -> None:
    # The question shares no word with the right chunk, so only one ranking has it.
    halfway = [hit(i) for i in range(10, 30)]
    by_meaning = [hit(1), *(hit(i) for i in range(40, 50)), *halfway]
    by_words = [*(hit(i) for i in range(60, 70)), *halfway]
    assert join_rankings([by_meaning, by_words])[0].position == 1


def test_a_blank_question_finds_nothing_and_words_need_no_model(
    root: Path, index: SqliteIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    refresh(root, index)
    assert search(index, FakeEmbedder(), "  ") == []

    def broken(self: FakeEmbedder, text: str) -> list[float]:
        raise EmbedderError("no model")

    monkeypatch.setattr(FakeEmbedder, "embed_query", broken)
    assert search(index, FakeEmbedder(), "Harbor", mode=SearchMode.WORDS)


def test_the_commands(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Fake(FakeEmbedder):
        def __enter__(self) -> "Fake":
            return self

        def __exit__(self, *_: object) -> None: ...

    monkeypatch.setattr("minutes.rag.cli.LlamaServer", lambda model: Fake())
    # The real handler would stay on for the rest of the test run.
    monkeypatch.setattr("minutes.rag.cli.signal.signal", lambda *_: None)
    run = CliRunner().invoke

    early = run(app, ["search", str(root), "Harbor"])
    assert early.exit_code == 1 and "run minutes index" in early.output.splitlines()[-1]
    done = run(app, ["index", str(root)])
    assert done.exit_code == 0, done.output
    assert "STATUS Indexing meetings" in done.output and "2 indexed" in done.output
    assert "OUTDATED []" in done.stdout.splitlines()

    day = json.loads((root / KICKOFF / "meta.json").read_text())["startedAt"][:10]
    found = run(app, ["search", str(root), "Harbor", "--since", "2026-09-01", "--until", day])
    assert found.exit_code == 0 and KICKOFF in found.output and RENATA not in found.output
    none = run(app, ["search", str(root), "Harbor", "--person", "Nobody"])
    assert none.output.strip() == "Nothing found"
    assert run(app, ["index", str(root / "missing")]).exit_code == 1
    assert run(app, ["search", str(root), "Harbor", "--until", "9999-12-31"]).exit_code == 2

    def damaged(*_: object, **__: object) -> None:
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr("minutes.rag.cli.find", damaged)
    failed = run(app, ["search", str(root), "Harbor"])
    assert failed.exit_code == 1 and "--rebuild" in failed.output.splitlines()[-1]
    unknown = run(app, ["index", str(root), "--model", "typo"])
    assert unknown.exit_code == 1 and "'typo'" in unknown.output.splitlines()[-1]

    monkeypatch.setattr("minutes.rag.cli.refresh_index", damaged)
    broken = run(app, ["index", str(root)])
    assert broken.exit_code == 1 and "--rebuild" in broken.output.splitlines()[-1]


def test_the_command_names_the_meetings_transcribed_after_their_summary_every_time(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Fake(FakeEmbedder):
        def __enter__(self) -> "Fake":
            return self

        def __exit__(self, *_: object) -> None: ...

    monkeypatch.setattr("minutes.rag.cli.LlamaServer", lambda model: Fake())
    monkeypatch.setattr("minutes.rag.cli.signal.signal", lambda *_: None)
    run = CliRunner().invoke
    assert run(app, ["index", str(root)]).exit_code == 0
    shutil.copy(root / RENATA / "transcript.md", root / KICKOFF / "transcript.md")
    for _ in range(2):
        assert f'OUTDATED ["{KICKOFF}"]' in run(app, ["index", str(root)]).stdout.splitlines()
