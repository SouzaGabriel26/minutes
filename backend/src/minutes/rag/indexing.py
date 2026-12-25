"""Keeps the search index in step with the meetings.

Every run looks at every meeting and embeds only the ones whose chunks changed: a new
summary, a voice the user named, a new title. A meeting is searchable only
while its summary is about its transcript, so one that was transcribed again leaves the
index until it is summarized again.
"""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from minutes.domain.chunk import MeetingChunk
from minutes.domain.enrichment import Enrichment
from minutes.formats.transcript_md import format_speaker_label
from minutes.ports.embedder import Document, Embedder
from minutes.ports.repository import (
    MeetingId,
    MeetingNotFoundError,
    MeetingRepository,
    StoredMeeting,
)
from minutes.ports.search_index import IndexedMeeting, SearchIndex
from minutes.rag.chunking import MAX_CHUNK_TOKENS, keyed_chunks, searched_text
from minutes.summary.evidence import evidence_problems

log = logging.getLogger(__name__)


@dataclass(slots=True)
class IndexReport:
    """Meeting ids by what happened to them."""

    indexed: list[MeetingId] = field(default_factory=list)
    unchanged: list[MeetingId] = field(default_factory=list)
    removed: list[MeetingId] = field(default_factory=list)  # were searchable before this run
    not_summarized: list[MeetingId] = field(default_factory=list)
    outdated: list[MeetingId] = field(default_factory=list)  # transcribed after the summary
    # Files that could not be read, with the reason. What the index had stays.
    unreadable: dict[MeetingId, str] = field(default_factory=dict)
    chunks: int = 0  # embedded in this run


def refresh_index(
    repo: MeetingRepository,
    index: SearchIndex,
    embedder: Embedder,
    status: Callable[[str], None],
    max_tokens: int = MAX_CHUNK_TOKENS,
    contexts: bool = True,
) -> IndexReport:
    """Raises `EmbedderError` or `SearchIndexError`. The meetings already done stay
    indexed, so running it again goes on from there. `contexts` False leaves the LLM's
    sentences out, to measure what they are worth."""
    report = IndexReport()
    known = index.meetings()
    entries = repo.list_meetings()

    def take_out(meeting_id: MeetingId, keep: IndexedMeeting | None = None) -> None:
        old = known.get(meeting_id)
        if old is None:
            return
        if keep is None:
            index.remove(meeting_id)
        elif old != keep:
            index.replace(meeting_id, keep, (), ())
        if old.chunks is not None:
            report.removed.append(meeting_id)

    for gone in sorted(set(known) - {e.id for e in entries}):
        take_out(gone)

    for i, entry in enumerate(entries, 1):
        try:
            stored = repo.load(entry.id)
            source, chunks = _read(repo, stored, max_tokens, contexts)
        except MeetingNotFoundError:  # deleted since it was listed
            take_out(entry.id)
            continue
        except (ValueError, OSError) as e:
            report.unreadable[entry.id] = str(e)
            continue
        old = known.get(entry.id)
        if stored.summary is None or not stored.transcript:
            take_out(entry.id)
            report.not_summarized.append(entry.id)
        elif old and old.summary == source.summary and old.transcript != source.transcript:
            # The old transcript's hash is kept: it is the one this summary is about.
            take_out(entry.id, replace(old, chunks=None))
            report.outdated.append(entry.id)
        elif source.chunks is None:
            take_out(entry.id, source)
            report.outdated.append(entry.id)
        elif old == source:
            report.unchanged.append(entry.id)
        else:
            status(f"Indexing meetings ({i}/{len(entries)})")
            vectors = embedder.embed_documents(
                [Document(searched_text(c), c.title) for c in chunks]
            )
            index.replace(entry.id, source, chunks, vectors)
            report.indexed.append(entry.id)
            report.chunks += len(chunks)
    return report


def _read(
    repo: MeetingRepository, stored: StoredMeeting, max_tokens: int, contexts: bool
) -> tuple[IndexedMeeting, tuple[MeetingChunk, ...]]:
    turns = stored.transcript or ()
    # Plain text and not a repr: these two are compared across versions of Minutes, and a
    # new field in a dataclass must not make every meeting look transcribed again.
    said = "\n".join(f"{t.start_ms} {format_speaker_label(t.speaker)}: {t.text}" for t in turns)
    written = "" if stored.summary is None else stored.summary.markdown
    source = IndexedMeeting(_hash(said), summary_hash(written), None)
    keyed = read_chunks(repo, stored, max_tokens)
    if keyed is None:
        return source, ()
    known = saved_enrichment(repo, stored.id).contexts if contexts else {}
    chunks = tuple(replace(chunk, context=known.get(key, "")) for key, chunk in keyed)
    # The repr holds every field; if it changes with the code, the chunks are embedded again.
    return replace(source, chunks=_hash(repr(chunks))), chunks


def read_chunks(
    repo: MeetingRepository, stored: StoredMeeting, max_tokens: int = MAX_CHUNK_TOKENS
) -> tuple[tuple[str, MeetingChunk], ...] | None:
    """The meeting's chunks with their keys, or None when its summary is about another
    transcript. Raises ValueError or OSError for a file that cannot be read."""
    turns = stored.transcript or ()
    summary = repo.load_structured_summary(stored.id)
    # Every quote was in the transcript when the summary was saved. One that is not there
    # now means another transcript, also in a meeting this index never saw before.
    # Names are left out: they may quote a note, which the user can edit.
    if summary is not None and evidence_problems(replace(summary, speakers=()), turns):
        return None
    return keyed_chunks(
        stored.id,
        stored.meeting,
        turns,
        stored.notes or (),
        summary,
        repo.load_speaker_names(stored.id),
        max_tokens,
    )


def saved_enrichment(repo: MeetingRepository, meeting_id: MeetingId) -> Enrichment:
    """The meeting's enrichment. An unreadable file only loses what it added: the
    meeting is as searchable as before it was enriched."""
    try:
        return repo.load_enrichment(meeting_id)
    except (ValueError, OSError, MeetingNotFoundError) as e:
        log.warning("cannot read the enrichment of %s: %s", meeting_id, e)
        return Enrichment()


def summary_hash(markdown: str) -> str:
    """`IndexedMeeting.summary`: tells whether a summary is still the indexed one."""
    return _hash(markdown)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
