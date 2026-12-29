"""The agent's tools over the dataset's meetings."""

import shutil
import unicodedata
from pathlib import Path

import pytest

from chat_fakes import LIBRARY, NOW, index_folder, tools
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.domain.chat import ListMeetings, MeetingState, ReadAround, ReadSummary, SearchPassages
from minutes.domain.chunk import ChunkKind
from minutes.ports.repository import MeetingNotFoundError

CORVO = "2026-10-14-interview-corvo"
LUMEN = "2026-10-08-interview-lumen"
NO_SUMMARY = "2026-10-29-harbor-sync"


def test_searches_what_one_person_said(library: Path, library_index: SqliteIndex) -> None:
    found = tools(library, library_index)
    found.run(SearchPassages("SMS", person="Priya", kinds=frozenset({ChunkKind.SPEECH})))
    passages = [s for s in found.sources.values() if s.kind]
    assert passages
    assert all("Priya" in s.text for s in passages)


def test_a_search_names_the_meetings_it_could_not_read(
    library: Path, library_index: SqliteIndex
) -> None:
    result = tools(library, library_index).run(
        SearchPassages("webhook", since=NOW.date().replace(day=29), until=NOW.date())
    )
    assert "Nothing found." in result
    assert NO_SUMMARY in result
    assert "the user has to summarize it first" in result


def test_the_chat_of_a_meeting_never_reads_another(
    library: Path, library_index: SqliteIndex
) -> None:
    found = tools(library, library_index, LUMEN)
    for call in (
        ListMeetings(),
        SearchPassages("salary equity remote Corvo Pay"),
        SearchPassages("salary", meeting_id=CORVO),
        ReadSummary(CORVO),
        ReadAround(1, 5, 5),
    ):
        found.run(call)
    assert {s.meeting_id for s in found.sources.values()} == {LUMEN}
    assert "can only read" in found.run(ReadSummary(CORVO))


def test_a_scope_that_is_not_a_meeting_is_an_error(
    library: Path, library_index: SqliteIndex
) -> None:
    with pytest.raises(MeetingNotFoundError):
        tools(library, library_index, "../elsewhere")


def test_a_deleted_meeting_is_not_found_by_an_old_index(tmp_path: Path) -> None:
    for meeting in (LUMEN, CORVO):
        shutil.copytree(LIBRARY / meeting, tmp_path / meeting)
    index_folder(tmp_path)
    shutil.rmtree(tmp_path / CORVO)
    with SqliteIndex.open(tmp_path / INDEX_NAME, "fake") as index:
        found = tools(tmp_path, index)
        found.run(SearchPassages("salary equity remote"))
    assert {s.meeting_id for s in found.sources.values()} <= {LUMEN}


def test_a_person_counts_as_attendee_or_shown_name(
    library: Path, library_index: SqliteIndex
) -> None:
    found = tools(library, library_index)
    assert found.run(ListMeetings(person="Davi")).startswith("2 meetings")
    assert found.run(ListMeetings(person="me")).startswith("17 meetings")
    assert found.run(ListMeetings(summarized=False)).startswith("1 meeting in")


def test_days_are_the_users(library: Path, library_index: SqliteIndex) -> None:
    # Harbor's requirements call started at 00:30 UTC on October 1: still September for them.
    until = NOW.date().replace(month=9, day=30)
    assert tools(library, library_index).run(ListMeetings(until=until)).startswith("2 meetings")


def test_reading_around_says_where_the_meeting_starts_and_ends(
    library: Path, library_index: SqliteIndex
) -> None:
    found = tools(library, library_index)
    found.run(ReadSummary(LUMEN))
    from_start = found.run(ReadAround(1, 0, 1))  # [1] is the meeting itself
    assert from_start.startswith("(the meeting starts here)")
    everything = [found.run(ReadAround(1, 0, 99))]
    speech = [c for c in library_index.read(LUMEN) if c.kind is ChunkKind.SPEECH]
    shown = [s for s in found.sources.values() if s.kind is ChunkKind.SPEECH]
    assert len(shown) == min(len(speech), 6)
    assert "(already shown)" in everything[0]


def test_a_call_that_makes_no_sense_is_explained(library: Path, library_index: SqliteIndex) -> None:
    found = tools(library, library_index)
    assert "no [9]" in found.run(ReadAround(9, 0, 1))
    assert "no meeting with the id" in found.run(ReadSummary("nope"))
    assert "empty" in found.run(SearchPassages("  "))


def test_a_meeting_whose_meta_broke_is_unreadable_though_indexed(tmp_path: Path) -> None:
    shutil.copytree(LIBRARY / LUMEN, tmp_path / LUMEN)
    index_folder(tmp_path)
    (tmp_path / LUMEN / "meta.json").write_text("{")
    with SqliteIndex.open(tmp_path / INDEX_NAME, "fake") as index:
        assert tools(tmp_path, index, LUMEN).state(LUMEN) is MeetingState.UNREADABLE


def test_a_new_summary_makes_an_outdated_meeting_wait_only_for_the_index(tmp_path: Path) -> None:
    shutil.copytree(LIBRARY / LUMEN, tmp_path / LUMEN)
    index_folder(tmp_path)
    transcript = tmp_path / LUMEN / "transcript.md"
    transcript.write_text(transcript.read_text() + "\n**[01:00:00] You:** One more thing.\n")
    index_folder(tmp_path)
    with SqliteIndex.open(tmp_path / INDEX_NAME, "fake") as index:
        assert tools(tmp_path, index).state(LUMEN) is MeetingState.OUTDATED
        (tmp_path / LUMEN / "summary.md").write_text("# A new summary\n")
        assert tools(tmp_path, index).state(LUMEN) is MeetingState.NOT_INDEXED


def test_an_accented_meeting_is_found_however_the_model_writes_it(tmp_path: Path) -> None:
    name = "2026-10-05 10h00 Reunião de Lançamento"
    on_disk, written = (unicodedata.normalize(form, name) for form in ("NFD", "NFC"))
    source = next(f for f in sorted(LIBRARY.iterdir()) if (f / "summary.json").exists())
    shutil.copytree(source, tmp_path / on_disk)
    index_folder(tmp_path)
    with SqliteIndex.open(tmp_path / INDEX_NAME, "fake") as index:
        agent = tools(tmp_path, index)
        summary = agent.run(ReadSummary(written))
        found = agent.run(SearchPassages("the", meeting_id=written))
        assert "There is no meeting" not in summary + found
        assert {s.meeting_id for s in agent.sources.values()} == {on_disk}
