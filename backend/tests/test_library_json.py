from dataclasses import replace
from datetime import date, datetime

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
from minutes.formats.library_json import decode_library, encode_library

LIBRARY = Library(
    asked_at=datetime.fromisoformat("2026-10-30T18:00:00-03:00"),
    meetings=(LibraryMeeting("planning", "planning"), LibraryMeeting("sync", "client call")),
    questions=(
        Question(
            id="how-many",
            kind=QuestionKind.COUNT,
            language="pt",
            scope=None,
            text="Quantas reuniões em outubro?",
            answer="Uma.",
            meetings=("planning",),
            filter=MeetingFilter(from_date=date(2026, 10, 1), summarized=False),
        ),
        Question(
            id="what-date",
            kind=QuestionKind.DECISION,
            language="en",
            scope="planning",
            text="When do we launch?",
            answer="Friday.",
            facts=(Fact("Friday.", (Passage("planning", "speech", 61_000, "on Friday"),)),),
        ),
    ),
)


def test_round_trip() -> None:
    text = encode_library(LIBRARY)
    assert decode_library(text) == LIBRARY
    assert encode_library(decode_library(text)) == text


def test_is_readable_and_leaves_out_empty_keys() -> None:
    text = encode_library(LIBRARY)
    assert "reuniões" in text
    assert '"at": "00:01:01"' in text
    assert '"from": "2026-10-01"' in text
    assert '"summarized": false' in text  # false is a filter, not an absent one
    assert '"to"' not in text
    assert text.count('"facts"') == text.count('"filter"') == 1


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"kind": "count"', '"kind": "guess"'),
        ('"source": "speech"', '"source": "audio"'),
        ('"scope": "planning"', '"scopes": "planning"'),
        ('"at": "00:01:01"', '"at": "61"'),
        ('"from": ', '"from_date": '),
        ("-03:00", ""),  # "this week" needs the user's timezone
        ('"schema_version": 1', '"schema_version": 2'),
    ],
)
def test_rejects_what_it_does_not_know(old: str, new: str) -> None:
    text = encode_library(LIBRARY)
    assert old in text
    with pytest.raises(ValueError):
        decode_library(text.replace(old, new))


def test_rejects_a_fact_without_passages() -> None:
    question = replace(LIBRARY.questions[1], facts=(Fact("Friday.", ()),))
    with pytest.raises(ValueError):
        decode_library(encode_library(replace(LIBRARY, questions=(question,))))
