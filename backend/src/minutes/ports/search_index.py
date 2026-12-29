"""Where the chunks and their vectors are kept and looked up.

The index is derived from the meetings' files: it can always be deleted and rebuilt.
The only adapter is one SQLite file (`adapters/sqlite_index.py`).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from minutes.domain.chunk import MeetingChunk
from minutes.domain.search import SearchFilter, SearchHit
from minutes.ports.repository import MeetingId


class SearchIndexError(RuntimeError):
    """There is no index, it was made with another model, or SQLite cannot open it."""


class IndexNotMadeError(SearchIndexError):
    """There is no index this version can search. Updating the index makes it."""


@dataclass(frozen=True, slots=True)
class IndexedMeeting:
    """What a meeting looked like when it was indexed, as hashes."""

    transcript: str
    summary: str
    # None: taken out of search because the transcript changed after the summary. The
    # entry stays, so the next run still knows which transcript the summary is about.
    chunks: str | None


class SearchIndex(Protocol):
    def meetings(self) -> Mapping[MeetingId, IndexedMeeting]: ...

    def replace(
        self,
        meeting_id: MeetingId,
        source: IndexedMeeting,
        chunks: Sequence[MeetingChunk],
        vectors: Sequence[Sequence[float]],
    ) -> None:
        """Puts these chunks in place of all the meeting had. Atomic: a search, or a
        job cancelled halfway, sees the old chunks or the new ones."""
        ...

    def remove(self, meeting_id: MeetingId) -> None: ...

    def read(self, meeting_id: MeetingId) -> tuple[MeetingChunk, ...]:
        """All the meeting's chunks; each one's place is its `SearchHit.position`. Empty
        when the meeting is not searchable."""
        ...

    def nearest(self, vector: Sequence[float], limit: int, where: SearchFilter) -> list[SearchHit]:
        """By meaning, best first. The filter applies before the limit."""
        ...

    def matching(self, text: str, limit: int, where: SearchFilter) -> list[SearchHit]:
        """Chunks with any of the words of `text`, best first. Case and accents do not count."""
        ...
