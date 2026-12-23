"""The search index over a real SQLite file, with hand-made vectors."""

import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.domain.chunk import ChunkKind, ChunkSpeaker, MeetingChunk
from minutes.domain.search import SearchFilter, SearchHit
from minutes.ports.search_index import IndexedMeeting, SearchIndex, SearchIndexError

START = datetime(2026, 12, 1, 14, 0, tzinfo=UTC)
SOURCE = IndexedMeeting("t", "s", "c")
ALL = SearchFilter()


def chunk(text: str, meeting: str = "m1", **changes: object) -> MeetingChunk:
    base = MeetingChunk(
        kind=ChunkKind.SPEECH,
        text=text,
        meeting_id=meeting,
        title="Sync",
        started_at=START,
        attendees=("Bia", "Ana Souza"),
        speakers=(ChunkSpeaker("Them", "Ana Souza"),),
        start_ms=0,
        end_ms=1_000,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / INDEX_NAME


@pytest.fixture
def index(path: Path) -> Iterator[SqliteIndex]:
    with SqliteIndex.create_or_open(path, "model", 2) as opened:
        yield opened


def add(index: SearchIndex, *chunks: MeetingChunk) -> None:
    """One meeting. The vectors turn away from (1, 0) from one chunk to the next."""
    vectors = [[1.0, float(i)] for i in range(len(chunks))]
    index.replace(chunks[0].meeting_id, SOURCE, chunks, vectors)


def words(index: SearchIndex, text: str, where: SearchFilter = ALL) -> list[str]:
    return [h.chunk.text for h in index.matching(text, 10, where)]


def near(index: SearchIndex, where: SearchFilter = ALL, limit: int = 10) -> list[str]:
    return [h.chunk.text for h in index.nearest([1.0, 0.0], limit, where)]


def test_a_hit_holds_the_whole_chunk_and_its_place(index: SqliteIndex) -> None:
    first = chunk("Hello")
    note = chunk("a note", kind=ChunkKind.NOTE, speakers=(), start_ms=None, end_ms=None)
    add(index, first, note)
    hits = index.nearest([1.0, 0.0], 10, ALL)
    assert [(h.chunk, h.position) for h in hits] == [(first, 0), (note, 1)]
    assert hits[0].score == pytest.approx(1)  # the cosine: same direction


def test_words_ignore_case_and_accents_and_are_never_syntax(index: SqliteIndex) -> None:
    add(index, chunk("A reunião de orçamento"), chunk("O deploy do SSO"))
    assert words(index, "ORCAMENTO") == ["A reunião de orçamento"]
    assert words(index, "orc\u0327amento") == ["A reunião de orçamento"]
    assert words(index, 'sso" AND (deploy* NEAR') == ["O deploy do SSO"]
    assert words(index, "?! ...") == []


def test_replacing_a_meeting_leaves_nothing_of_the_old_one(path: Path, index: SqliteIndex) -> None:
    add(index, chunk("confidential alpha"), chunk("confidential beta"))
    add(index, chunk("gamma"))
    assert words(index, "confidential") == []
    assert near(index) == ["gamma"]
    index.remove("m1")
    assert near(index) == [] and index.meetings() == {}
    index.close()
    assert b"confidential" not in path.read_bytes()


def test_a_failed_replace_keeps_the_old_chunks(index: SqliteIndex) -> None:
    add(index, chunk("old"))
    with pytest.raises(sqlite3.Error):
        index.replace("m1", SOURCE, [chunk("new"), chunk("bad")], [[1.0, 0.0], [1.0]])
    assert near(index) == ["old"] == words(index, "old new")


def test_a_full_disk_is_the_error_and_keeps_the_old_chunks(path: Path, index: SqliteIndex) -> None:
    add(index, chunk("old"))
    pages = index._db.execute("PRAGMA page_count").fetchone()[0]
    index._db.execute(f"PRAGMA max_page_count = {pages}")
    with pytest.raises(sqlite3.OperationalError, match="full"):
        add(index, chunk("new " * 100_000))
    assert near(index) == ["old"]


def test_a_search_never_mixes_two_versions_of_the_index(
    path: Path, index: SqliteIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(index, chunk("one"), chunk("two"))
    monkeypatch.setattr("minutes.adapters.sqlite_index.BUSY_TIMEOUT_S", 0.05)
    read = SqliteIndex._hit
    with SqliteIndex.create_or_open(path, "model", 2) as writer:

        def hit_while_writing(self: SqliteIndex, key: int, score: float) -> SearchHit:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                writer.remove("m1")
            return read(self, key, score)

        monkeypatch.setattr(SqliteIndex, "_hit", hit_while_writing)
        assert near(index) == ["one", "two"] and words(index, "two") == ["two"]
        writer.remove("m1")  # once the search is over
        assert near(index) == []


def test_filters_apply_before_the_limit(index: SqliteIndex) -> None:
    add(index, *(chunk(f"speech {i}") for i in range(20)), chunk("note 1", kind=ChunkKind.NOTE))
    add(index, chunk("speech other", "m2", started_at=START + timedelta(days=1)))
    notes = SearchFilter(kinds=frozenset({ChunkKind.NOTE}))
    assert near(index, notes, limit=1) == ["note 1"] == words(index, "speech note", notes)
    for where in (
        SearchFilter(meetings=frozenset({"m2"})),
        SearchFilter(since=START + timedelta(days=1)),
    ):
        assert near(index, where, limit=1) == ["speech other"] == words(index, "speech", where)
    assert "speech other" not in near(index, SearchFilter(until=START + timedelta(days=1)), 50)
    assert near(index, SearchFilter(meetings=frozenset())) == []


@pytest.mark.parametrize(
    ("asked", "found"),
    [
        ("ana", ["ana"]),
        ("Ana Souza", ["ana"]),
        ("Ana Lima", []),
        ("me", ["you"]),
        ("Me", ["you"]),
        ("Bia Reis", ["you"]),  # known only as "Bia"
        ("them (speaker 2)", ["unnamed"]),
        ("", []),
    ],
)
def test_a_person_is_a_name_the_user_or_a_label(
    index: SqliteIndex, asked: str, found: list[str]
) -> None:
    add(
        index,
        chunk("ana"),
        chunk("you", speakers=(ChunkSpeaker("You", "Bia"),)),
        chunk("unnamed", speakers=(ChunkSpeaker("Them (Speaker 2)", None),)),
        chunk("a note", kind=ChunkKind.NOTE, speakers=()),
    )
    assert near(index, SearchFilter(person=asked)) == found


def test_another_model_drops_the_chunks_and_keeps_what_is_known(
    path: Path, index: SqliteIndex
) -> None:
    add(index, chunk("a"))
    index.replace("m2", IndexedMeeting("t", "s", None), (), ())
    index.close()
    with pytest.raises(SearchIndexError, match="another embedding model"):
        SqliteIndex.open(path, "bigger")
    with SqliteIndex.create_or_open(path, "bigger", 3) as again:
        assert again.nearest([1.0, 0.0, 0.0], 10, ALL) == []
        assert words(again, "a") == []
        # m1 differs from any real hash, so it is embedded again; m2 is still outdated.
        assert again.meetings() == {
            "m1": IndexedMeeting("t", "s", ""),
            "m2": IndexedMeeting("t", "s", None),
        }


def test_reopening_keeps_the_index_and_rebuild_does_not(path: Path, index: SqliteIndex) -> None:
    add(index, chunk("a"))
    index.close()
    with SqliteIndex.create_or_open(path, "model", 2) as again:
        assert near(again) == ["a"]
    with SqliteIndex.open(path, "model") as reader:
        assert near(reader) == ["a"]
    with SqliteIndex.create_or_open(path, "model", 2, rebuild=True) as empty:
        assert near(empty) == []


def test_searching_without_an_index_says_what_to_run(path: Path) -> None:
    with pytest.raises(SearchIndexError, match="run minutes index"):
        SqliteIndex.open(path, "model")
    assert not path.exists()


def test_an_index_that_cannot_be_read_is_made_again(path: Path) -> None:
    path.write_bytes(b"not a database, for more than a hundred bytes" * 10)
    with pytest.raises(SearchIndexError):
        SqliteIndex.open(path, "model")
    with SqliteIndex.create_or_open(path, "model", 2) as made:
        add(made, chunk("a"))
        assert near(made) == ["a"]
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(SearchIndexError, match="another version"):
        SqliteIndex.open(path, "model")
    with SqliteIndex.create_or_open(path, "model", 2) as made:
        assert near(made) == []


def test_a_busy_index_is_an_error_and_is_not_deleted(
    path: Path, index: SqliteIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(index, chunk("a"))
    monkeypatch.setattr("minutes.adapters.sqlite_index.BUSY_TIMEOUT_S", 0.05)
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN EXCLUSIVE")
    with pytest.raises(SearchIndexError, match="locked"):
        SqliteIndex.create_or_open(path, "model", 2)
    other.execute("ROLLBACK")
    other.close()
    assert near(index) == ["a"]
