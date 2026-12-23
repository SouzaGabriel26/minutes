"""The committed question dataset. That it is valid is checked with the scripts
(`test_fixture_dataset.py`, through `minutes fixtures check`); this checks that it
covers what the evals need."""

from minutes.domain.library import Library, QuestionKind
from minutes.fixtures.cli import DEFAULT_LIBRARY_DIR
from minutes.fixtures.library import LIBRARY, MEETINGS, load_meeting
from minutes.formats.library_json import decode_library


def committed() -> Library:
    return decode_library((DEFAULT_LIBRARY_DIR / LIBRARY).read_text(encoding="utf-8"))


def test_covers_every_kind_of_question_from_both_chats() -> None:
    questions = committed().questions
    assert {q.kind for q in questions} == set(QuestionKind)
    # Not listing: counting meetings is a question for the home chat.
    scoped = {q.kind for q in questions if q.scope is not None}
    assert scoped >= {
        QuestionKind.READ_AFTER,
        QuestionKind.BY_SPEAKER,
        QuestionKind.ACTION_ITEMS,
        QuestionKind.DECISION,
        QuestionKind.NOT_FOUND,
        QuestionKind.OFF_TOPIC,
        QuestionKind.NO_SUMMARY,
    }


def test_has_both_languages_and_meetings_that_look_alike() -> None:
    library = committed()
    root = DEFAULT_LIBRARY_DIR / MEETINGS
    meetings = [load_meeting(root, m.id) for m in library.meetings]
    assert {m.meeting.language for m in meetings} == {"pt", "en"}
    assert {q.language for q in library.questions} == {"pt", "en"}
    titles = [m.meeting.title for m in meetings]
    assert len(set(titles)) < len(titles)
    assert sum(m.summary is None for m in meetings) == 1
