"""`SearchIndex` in one SQLite file: the chunks, their vectors (sqlite-vec) and a
full-text index (FTS5). SQLite runs inside the Python process, so there is no
database server to install or start.

Vectors are compared one by one, with no approximate index: exact, and fast enough
for the tens of thousands of chunks a thousand hours of meetings make.
"""

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Self

import sqlite_vec

from minutes.domain.chunk import ChunkKind, ChunkSpeaker, MeetingChunk
from minutes.domain.search import SearchFilter, SearchHit
from minutes.ports.repository import MeetingId
from minutes.ports.search_index import IndexedMeeting, SearchIndexError
from minutes.rag.chunking import USER_WORDS, YOU, name_matches
from minutes.text import normalize

# In the recordings folder. Hidden, so neither the app nor `list_meetings` sees it.
INDEX_NAME = ".search-index.sqlite3"
# Raise it when the tables below change: an index of another version is made again.
SCHEMA_VERSION = 1
BUSY_TIMEOUT_S = 30  # a search waits for the job that is writing, and the reverse
MAX_NEIGHBOURS = 4096  # sqlite-vec's own limit

SCHEMA = """
CREATE TABLE model (id TEXT NOT NULL, dimensions INTEGER NOT NULL);
CREATE TABLE meetings (
    id TEXT PRIMARY KEY,
    transcript_hash TEXT NOT NULL,
    summary_hash TEXT NOT NULL,
    chunks_hash TEXT              -- NULL: not searchable, see IndexedMeeting
);
CREATE TABLE chunks (
    id INTEGER PRIMARY KEY,       -- also the rowid in `vectors` and `words`
    meeting_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    title TEXT NOT NULL,
    started_at TEXT NOT NULL,     -- ISO 8601, as in meta.json
    started_ts REAL NOT NULL,     -- the same moment in seconds, to compare
    attendees TEXT NOT NULL,      -- JSON list
    start_ms INTEGER,
    end_ms INTEGER,
    UNIQUE (meeting_id, position)
);
CREATE TABLE speakers (chunk_id INTEGER NOT NULL, label TEXT, name TEXT);
CREATE INDEX speakers_of_chunk ON speakers (chunk_id);
CREATE VIRTUAL TABLE words USING fts5(title, text, tokenize = 'unicode61 remove_diacritics 2');
-- Deleting a meeting erases its words from the file, not only from the results.
INSERT INTO words (words, rank) VALUES ('secure-delete', 1);
"""


class SqliteIndex:
    """Implements `minutes.ports.search_index.SearchIndex`. Close it when done."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db

    @classmethod
    def open(cls, path: Path, model_id: str) -> Self:
        """An index to search. Raises `SearchIndexError` when it has to be made first."""
        if not path.is_file():
            raise SearchIndexError("There is no search index yet — run minutes index")
        db = _connect(path)
        try:
            if _version(db) != SCHEMA_VERSION:
                raise SearchIndexError(
                    "The search index is from another version of Minutes — run minutes index"
                )
            found = db.execute("SELECT id FROM model").fetchone()
            if found is None or found[0] != model_id:
                raise SearchIndexError(
                    "The search index was made with another embedding model — run minutes index"
                )
        except sqlite3.DatabaseError as e:
            db.close()
            raise SearchIndexError(f"cannot read the search index: {e}") from e
        except BaseException:
            db.close()
            raise
        return cls(db)

    @classmethod
    def create_or_open(
        cls, path: Path, model_id: str, dimensions: int, rebuild: bool = False
    ) -> Self:
        """An index to write. One this version cannot read is deleted, since it can be
        made again; with another model, or with `rebuild`, every chunk is dropped but
        what is known about each meeting stays."""
        try:
            db = _connect(path)
            try:
                if _version(db) not in (0, SCHEMA_VERSION):
                    raise sqlite3.DatabaseError("another schema version")
                cls._prepare(db, model_id, dimensions, rebuild)
            except BaseException:
                db.close()
                raise
        except sqlite3.OperationalError as e:
            # Locked, read-only or a full disk: the file may be fine, so it stays.
            raise SearchIndexError(f"cannot write the search index: {e}") from e
        except sqlite3.DatabaseError:
            for suffix in ("", "-journal"):
                path.with_name(path.name + suffix).unlink(missing_ok=True)
            db = _connect(path)
            cls._prepare(db, model_id, dimensions, rebuild)
        return cls(db)

    @staticmethod
    def _prepare(db: sqlite3.Connection, model_id: str, dimensions: int, rebuild: bool) -> None:
        with _transaction(db):
            if _version(db) == 0:
                for statement in _statements(SCHEMA):
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            elif not rebuild and db.execute("SELECT id, dimensions FROM model").fetchall() == [
                (model_id, dimensions)
            ]:
                return
            for table in ("model", "chunks", "speakers", "words"):
                db.execute(f"DELETE FROM {table}")
            # An empty hash matches no chunks, so the meeting is indexed again; NULL stays.
            db.execute("UPDATE meetings SET chunks_hash = '' WHERE chunks_hash IS NOT NULL")
            db.execute("DROP TABLE IF EXISTS vectors")
            db.execute(
                "CREATE VIRTUAL TABLE vectors USING vec0("
                f"embedding float[{int(dimensions)}] distance_metric=cosine)"
            )
            db.execute("INSERT INTO model VALUES (?, ?)", (model_id, dimensions))

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    # --- writing ---

    def meetings(self) -> Mapping[MeetingId, IndexedMeeting]:
        rows = self._db.execute(
            "SELECT id, transcript_hash, summary_hash, chunks_hash FROM meetings"
        )
        return {row[0]: IndexedMeeting(*row[1:]) for row in rows}

    def replace(
        self,
        meeting_id: MeetingId,
        source: IndexedMeeting,
        chunks: Sequence[MeetingChunk],
        vectors: Sequence[Sequence[float]],
    ) -> None:
        with _transaction(self._db):
            self._delete(meeting_id)
            self._db.execute(
                "INSERT INTO meetings VALUES (?, ?, ?, ?)",
                (meeting_id, source.transcript, source.summary, source.chunks),
            )
            for position, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True)):
                self._insert(meeting_id, position, chunk, vector)

    def remove(self, meeting_id: MeetingId) -> None:
        with _transaction(self._db):
            self._delete(meeting_id)

    def _delete(self, meeting_id: MeetingId) -> None:
        mine = "(SELECT id FROM chunks WHERE meeting_id = ?)"
        for table, key in (("vectors", "rowid"), ("words", "rowid"), ("speakers", "chunk_id")):
            self._db.execute(f"DELETE FROM {table} WHERE {key} IN {mine}", (meeting_id,))
        self._db.execute("DELETE FROM chunks WHERE meeting_id = ?", (meeting_id,))
        self._db.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))

    def _insert(
        self, meeting_id: MeetingId, position: int, chunk: MeetingChunk, vector: Sequence[float]
    ) -> None:
        added = self._db.execute(
            "INSERT INTO chunks (meeting_id, position, kind, text, title, started_at, started_ts,"
            " attendees, start_ms, end_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                meeting_id,
                position,
                chunk.kind.value,
                chunk.text,
                chunk.title,
                chunk.started_at.isoformat(),
                chunk.started_at.timestamp(),
                json.dumps(chunk.attendees, ensure_ascii=False),
                chunk.start_ms,
                chunk.end_ms,
            ),
        )
        key = added.lastrowid
        self._db.executemany(
            "INSERT INTO speakers VALUES (?, ?, ?)",
            [(key, s.label, s.name) for s in chunk.speakers],
        )
        self._db.execute(
            "INSERT INTO words (rowid, title, text) VALUES (?, ?, ?)",
            (key, chunk.title, chunk.text),
        )
        self._db.execute(
            "INSERT INTO vectors (rowid, embedding) VALUES (?, ?)",
            (key, sqlite_vec.serialize_float32(list(vector))),
        )

    # --- searching ---

    def read(self, meeting_id: MeetingId) -> tuple[MeetingChunk, ...]:
        with _transaction(self._db, write=False):
            keys = self._db.execute(
                "SELECT id FROM chunks WHERE meeting_id = ? ORDER BY position", (meeting_id,)
            ).fetchall()
            return tuple(self._hit(key, 0.0).chunk for (key,) in keys)

    def nearest(self, vector: Sequence[float], limit: int, where: SearchFilter) -> list[SearchHit]:
        condition, values = _condition(where)
        return self._ranked(
            f"SELECT rowid, 1 - distance FROM vectors WHERE embedding MATCH ? AND k = ?{condition}",
            [sqlite_vec.serialize_float32(list(vector)), min(limit, MAX_NEIGHBOURS), *values],
        )

    def matching(self, text: str, limit: int, where: SearchFilter) -> list[SearchHit]:
        # Each word in quotes, so none is read as FTS5 syntax (AND, *, a stray quote).
        # NFC, since \w does not match an accent typed as a separate character.
        found = re.findall(r"\w+", unicodedata.normalize("NFC", text))
        words = " OR ".join(f'"{w}"' for w in dict.fromkeys(found))
        if not words:
            return []
        condition, values = _condition(where)
        return self._ranked(
            # bm25 is lower for a better match.
            f"SELECT rowid, -bm25(words) FROM words WHERE words MATCH ?{condition}"
            " ORDER BY bm25(words), rowid LIMIT ?",
            [words, *values, limit],
        )

    def _ranked(self, query: str, values: Sequence[object]) -> list[SearchHit]:
        """The chunks behind the query's (rowid, score) rows, best first."""
        # One transaction: if `minutes index` wrote between finding the rows and reading
        # them, a rowid could be gone, or belong to another meeting.
        with _transaction(self._db, write=False):
            rows = self._db.execute(query, values).fetchall()
            # Sorted here because sqlite-vec orders by distance alone, and a tie has to
            # come out the same every time.
            return [self._hit(k, score) for k, score in sorted(rows, key=lambda r: (-r[1], r[0]))]

    def _hit(self, key: int, score: float) -> SearchHit:
        row = self._db.execute(
            "SELECT meeting_id, position, kind, text, title, started_at, attendees, start_ms,"
            " end_ms FROM chunks WHERE id = ?",
            (key,),
        ).fetchone()
        meeting_id, position, kind, text, title, started_at, attendees, start_ms, end_ms = row
        speakers = self._db.execute(
            "SELECT label, name FROM speakers WHERE chunk_id = ? ORDER BY rowid", (key,)
        )
        chunk = MeetingChunk(
            kind=ChunkKind(kind),
            text=text,
            meeting_id=meeting_id,
            title=title,
            started_at=datetime.fromisoformat(started_at),
            attendees=tuple(json.loads(attendees)),
            speakers=tuple(ChunkSpeaker(label, name) for label, name in speakers),
            start_ms=start_ms,
            end_ms=end_ms,
        )
        return SearchHit(chunk, position, score)


def _condition(where: SearchFilter) -> tuple[str, list[str | float]]:
    """SQL that limits a search to the chunks the filter allows, before it ranks them."""
    parts: list[str] = []
    values: list[str | float] = []
    if where.meetings is not None:
        parts.append("meeting_id IN (SELECT value FROM json_each(?))")
        values.append(json.dumps(sorted(where.meetings)))
    if where.kinds is not None:
        parts.append("kind IN (SELECT value FROM json_each(?))")
        values.append(json.dumps(sorted(where.kinds)))
    if where.person is not None:
        parts.append("id IN (SELECT chunk_id FROM speakers WHERE is_person(?, label, name))")
        values.append(where.person)
    if where.since is not None:
        parts.append("started_ts >= ?")
        values.append(where.since.timestamp())
    if where.until is not None:
        parts.append("started_ts < ?")
        values.append(where.until.timestamp())
    if not parts:
        return "", []
    return f" AND rowid IN (SELECT id FROM chunks WHERE {' AND '.join(parts)})", values


def _is_person(asked: str, label: str | None, name: str | None) -> bool:
    """Whether the asked person can be this speaker. A first name finds a full one and
    a full name finds a first one: a search that shows one Ana too many is better than
    one that hides the right one."""
    asked = " ".join(asked.split())
    if label is not None and (
        asked.casefold() == label.casefold() or (label == YOU and normalize(asked) in USER_WORDS)
    ):
        return True
    return name is not None and (name_matches(asked, name) or name_matches(name, asked))


def _connect(path: Path) -> sqlite3.Connection:
    # Autocommit: `_transaction` says where each transaction starts and ends.
    # LangGraph runs the agent's steps in threads of its own, one at a time.
    db = sqlite3.connect(
        path, timeout=BUSY_TIMEOUT_S, isolation_level=None, check_same_thread=False
    )
    try:
        db.enable_load_extension(True)
        sqlite_vec.load(db)
        db.enable_load_extension(False)
    except (AttributeError, sqlite3.OperationalError) as e:
        # Some Pythons (python.org's, macOS's own) are built without extensions.
        db.close()
        raise SearchIndexError(
            f"this Python cannot load sqlite-vec ({e}); use the one uv manages: "
            "uv sync --managed-python"
        ) from e
    db.execute("PRAGMA secure_delete = ON")  # as above, for the other tables
    db.create_function("is_person", 3, _is_person, deterministic=True)
    return db


@contextmanager
def _transaction(db: sqlite3.Connection, write: bool = True) -> Iterator[None]:
    # IMMEDIATE takes the write lock first, so a second writer waits instead of failing.
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield
        db.execute("COMMIT")  # in the try: it fails too, when a search outlasts the timeout
    except BaseException:
        if db.in_transaction:  # a full disk makes SQLite roll back by itself
            db.execute("ROLLBACK")
        raise


def _version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


def _statements(script: str) -> list[str]:
    """`executescript` would commit the open transaction, so one statement at a time."""
    bare = re.sub(r"--.*", "", script)
    return [s.strip() for s in bare.split(";") if s.strip()]
