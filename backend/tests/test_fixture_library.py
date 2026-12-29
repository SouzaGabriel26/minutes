"""The checks on the question dataset, over a tiny library of two meetings: a
summarized planning, and a sync late at night that has no summary."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from minutes.domain.library import (
    Fact,
    Library,
    LibraryMeeting,
    MeetingFilter,
    Passage,
    Question,
    QuestionKind,
)
from minutes.domain.meeting import Meeting
from minutes.domain.speaker import Speaker
from minutes.domain.speakers import SpeakerName
from minutes.domain.summary import ActionItem, Evidence, Highlight, StructuredSummary, Topic
from minutes.domain.transcript import Note, Turn
from minutes.fixtures.library import library_problems
from minutes.formats.library_json import encode_library
from minutes.formats.meta_json import encode_meta
from minutes.formats.notes_md import encode_notes
from minutes.formats.speakers_json import encode_speaker_names
from minutes.formats.summary_json import encode_summary
from minutes.formats.transcript_md import encode_transcript
from minutes.summary.render import render_markdown

TURNS = [
    Turn(0, Speaker.you(), "When do we launch?"),
    Turn(3_000, Speaker.them(), "We launch on Friday. I'll write the notes."),
]
SUMMARY = StructuredSummary(
    title="Planning",
    language="en",
    tldr="The launch is on Friday.",
    highlights=(
        Highlight("launch date", "Launch", "It is on Friday.", Evidence(3_000, "launch on Friday")),
    ),
    other_topics=(Topic("Notes are needed.", Evidence(3_000, "write the notes")),),
    action_items=(
        ActionItem("Bruno", "Write the notes", None, Evidence(3_000, "I'll write the notes")),
    ),
)
PASSAGE = Passage("planning", "speech", 3_000, "we launch on Friday")
WHEN = Question(
    id="when",
    kind=QuestionKind.DECISION,
    language="en",
    scope=None,
    text="When do we launch?",
    answer="Friday.",
    facts=(Fact("Friday.", (PASSAGE,)),),
)
COUNT = Question(
    id="count",
    kind=QuestionKind.COUNT,
    language="en",
    scope=None,
    text="How many meetings in September?",
    answer="One.",
    meetings=("sync",),
    filter=MeetingFilter(from_date=date(2026, 9, 1), to_date=date(2026, 9, 30)),
)

Write = Callable[..., Path]


@pytest.fixture
def write(tmp_path: Path) -> Write:
    """Writes the library with these questions and returns its folder."""

    def write(*questions: Question) -> Path:
        planning = tmp_path / "meetings" / "planning"
        sync = tmp_path / "meetings" / "sync"
        for folder, start, attendees in (
            (planning, "2026-10-05T14:00:00+00:00", ("Ana", "Bruno")),
            (sync, "2026-10-01T00:30:00+00:00", ()),  # still September 30 for the user
        ):
            folder.mkdir(parents=True, exist_ok=True)
            started = datetime.fromisoformat(start)
            meta = encode_meta(Meeting(folder.name, started, "en", attendees=attendees))
            (folder / "meta.json").write_text(meta)
            (folder / "transcript.md").write_text(encode_transcript(folder.name, started, TURNS))
        (planning / "notes.md").write_text(encode_notes("planning", [Note(6_000, "launch date")]))
        (planning / "summary.json").write_text(encode_summary(SUMMARY))
        (planning / "summary.md").write_text(render_markdown(SUMMARY))
        names = (SpeakerName("Them", "Carla", "user", 1.0, True),)
        (sync / "speakers.json").write_text(encode_speaker_names(names))
        library = Library(
            asked_at=datetime.fromisoformat("2026-10-30T18:00:00-03:00"),
            meetings=(LibraryMeeting("planning", "planning"), LibraryMeeting("sync", "sync")),
            questions=questions,
        )
        (tmp_path / "library.json").write_text(encode_library(library))
        return tmp_path

    return write


def with_passage(passage: Passage, scope: str | None = None) -> Question:
    return replace(WHEN, scope=scope, facts=(Fact("Friday.", (passage,)),))


def test_a_valid_library_has_no_problems(write: Write) -> None:
    no_summary = replace(WHEN, id="sync", kind=QuestionKind.NO_SUMMARY, facts=())
    questions = (WHEN, COUNT, replace(no_summary, meetings=("sync",)))
    assert library_problems(write(*questions)) == []


@pytest.mark.parametrize(
    "passage",
    [
        Passage("planning", "note", 6_000, "Launch date"),
        Passage("planning", "summary", 3_000, "it is on Friday"),
        Passage("planning", "summary", 3_000, "notes are needed"),
        Passage("planning", "action_item", 3_000, "write the notes"),
    ],
)
def test_finds_a_passage_in_every_source(write: Write, passage: Passage) -> None:
    assert library_problems(write(with_passage(passage))) == []


@pytest.mark.parametrize(
    ("passage", "problem"),
    [
        (replace(PASSAGE, quote="on Monday"), "not found"),
        (replace(PASSAGE, quote="on Fri"), "not found"),  # whole words only
        (replace(PASSAGE, at_ms=0), "not found"),
        (replace(PASSAGE, source="note"), "not found"),
        (replace(PASSAGE, meeting="other"), "unknown meeting"),
        (replace(PASSAGE, meeting="sync"), "without a summary is not searchable"),
    ],
)
def test_reports_a_passage_that_is_not_there(write: Write, passage: Passage, problem: str) -> None:
    [found] = library_problems(write(with_passage(passage)))
    assert found.startswith("question when: ")
    assert problem in found


def test_reports_a_passage_outside_the_scope(write: Write) -> None:
    [found] = library_problems(write(with_passage(PASSAGE, scope="sync")))
    assert "outside the question's meeting" in found


@pytest.mark.parametrize(
    ("where", "expected"),
    [
        # Days are the user's: the sync is on October 1 in UTC.
        (MeetingFilter(to_date=date(2026, 9, 30)), ("sync",)),
        (MeetingFilter(from_date=date(2026, 10, 1)), ("planning",)),
        (MeetingFilter(type="planning"), ("planning",)),
        (MeetingFilter(person="Bruno"), ("planning",)),  # an attendee
        (MeetingFilter(person="Carla"), ("sync",)),  # a named voice, no attendees
        (MeetingFilter(summarized=False), ("sync",)),
        (MeetingFilter(), ("planning", "sync")),
    ],
)
def test_checks_a_listing_against_its_filter(
    write: Write, where: MeetingFilter, expected: tuple[str, ...]
) -> None:
    assert library_problems(write(replace(COUNT, filter=where, meetings=expected))) == []
    wrong = "sync" if expected == ("planning",) else "planning"
    others = tuple(m for m in expected if m != wrong) if len(expected) > 1 else (wrong,)
    [found] = library_problems(write(replace(COUNT, filter=where, meetings=others)))
    assert "as its filter selects" in found


@pytest.mark.parametrize(
    ("question", "problem"),
    [
        (replace(WHEN, facts=()), "needs facts"),
        (replace(WHEN, kind=QuestionKind.NOT_FOUND), "has no facts"),
        (replace(COUNT, filter=None), "a filter goes with"),
        (replace(WHEN, filter=MeetingFilter()), "a filter goes with"),
        (replace(WHEN, meetings=("planning",)), "use passages"),
        (replace(COUNT, meetings=("sync", "sync")), "is listed twice"),
        (replace(WHEN, scope="other"), "unknown meeting 'other'"),
        (
            replace(WHEN, kind=QuestionKind.NO_SUMMARY, facts=(), meetings=("planning",)),
            "meetings that have no summary",
        ),
        (
            replace(
                WHEN,
                kind=QuestionKind.NO_SUMMARY,
                scope="planning",
                facts=(),
                meetings=("sync",),
            ),
            "names that meeting",
        ),
    ],
)
def test_reports_a_question_that_does_not_fit_its_kind(
    write: Write, question: Question, problem: str
) -> None:
    [found] = library_problems(write(question))
    assert problem in found


def test_reports_a_repeated_question(write: Write) -> None:
    assert library_problems(write(WHEN, WHEN)) == ["question 'when' is used twice"]


@pytest.mark.parametrize(
    ("file", "old", "new", "problem"),
    [
        ("summary.json", "launch on Friday", "launch on Monday", "is not in a transcript line"),
        ("summary.md", "Friday", "Monday", "is not what summary.json renders to"),
        ("notes.md", "launch date", "budget", "one highlight per note"),
        ("transcript.md", "[00:00:03]", "[00:00:00]", "not in order"),
        ("meta.json", "startedAt", "started", "Field required"),
    ],
)
def test_reports_a_broken_meeting(
    write: Write, file: str, old: str, new: str, problem: str
) -> None:
    folder = write(COUNT)
    path = folder / "meetings" / "planning" / file
    assert old in path.read_text()
    path.write_text(path.read_text().replace(old, new))
    found = library_problems(folder)
    assert any(p.startswith("planning: ") and problem in p for p in found), found


def test_reports_folders_and_index_that_do_not_match(write: Write) -> None:
    folder = write(COUNT)
    (folder / "meetings" / "sync").rename(folder / "meetings" / "extra")
    assert library_problems(folder) == [
        "meeting 'sync' has no folder",
        "folder 'extra' is not in library.json",
    ]


def test_reports_a_missing_library(tmp_path: Path) -> None:
    [found] = library_problems(tmp_path)
    assert "invalid library.json" in found
