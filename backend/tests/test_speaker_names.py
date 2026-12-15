"""Names for the transcript's labels: the score, the threshold and speakers.json."""

import pytest

from minutes.domain.speakers import SpeakerName
from minutes.domain.summary import Evidence, SpeakerIdentity
from minutes.formats.speakers_json import decode_speaker_names, encode_speaker_names
from minutes.summary.names import SHOW_NAME, attendee_named, name_speakers

ONE, TWO = "Them (Speaker 1)", "Them (Speaker 2)"
SAID = Evidence(5_000, "Marcus, your update?")


def who(label: str, name: str | None, confidence: str | None = "high") -> SpeakerIdentity:
    return SpeakerIdentity(label, name, None, SAID if name else None, confidence)


def test_a_sure_name_is_shown_and_a_guess_is_not() -> None:
    names = name_speakers([ONE, TWO], [who(ONE, "Marcus", "high"), who(TWO, "Elena", "low")])
    assert [(n.label, n.name, n.shown) for n in names] == [
        (ONE, "Marcus", True),
        (TWO, "Elena", False),
    ]
    assert all(n.source == "inferred" for n in names)


def test_the_attendee_list_moves_the_score_and_spells_the_name() -> None:
    attendees = ["Ana Lima", "Marcus Webb", "Elena Rossi"]
    names = name_speakers(
        [ONE, TWO], [who(ONE, "marcus", "medium"), who(TWO, "Priya", "high")], attendees
    )
    marcus, priya = names
    assert (marcus.name, marcus.shown) == ("Marcus Webb", True)  # medium, but on the list
    assert marcus.score >= SHOW_NAME
    assert (priya.name, priya.shown) == ("Priya", False)  # sure, but nobody of that name came


def test_one_remote_attendee_and_one_label_needs_no_llm() -> None:
    names = name_speakers(["Them"], [], ["Ana", "Bruno Costa"])
    assert names == (SpeakerName("Them", "Bruno Costa", "attendee", 1.0, True),)


def test_the_user_s_name_wins() -> None:
    names = name_speakers([ONE], [who(ONE, "Marcus")], user={ONE: "Marco"})
    assert names == (SpeakerName(ONE, "Marco", "user", 1.0, True),)


def test_unnamed_and_unknown_labels_are_left_out() -> None:
    names = name_speakers([ONE], [who(ONE, None), who(TWO, "Elena")])
    assert names == ()


def test_attendee_named_by_first_name_only_when_unique() -> None:
    attendees = ["Marcus Webb", "Marcus Lee", "Élena Rossi"]
    assert attendee_named("Elena", attendees) == "Élena Rossi"
    assert attendee_named("marcus webb", attendees) == "Marcus Webb"
    assert attendee_named("Marcus", attendees) is None
    assert attendee_named("Sam", attendees) is None


def test_speakers_json_round_trips() -> None:
    names = (
        SpeakerName(ONE, "Marcus Webb", "inferred", 0.95, True),
        SpeakerName(TWO, "Ana", "user", 1.0, True),
    )
    assert decode_speaker_names(encode_speaker_names(names)) == names


@pytest.mark.parametrize(
    "text",
    [
        '{"schema_version": 2, "speakers": []}',
        '{"schema_version": 1, "speakers": [{"label": "Them", "name": "", "source": "user",'
        ' "score": 1.0, "shown": true}]}',
        '{"schema_version": 1, "speakers": [{"label": "Them", "name": "A", "source": "guess",'
        ' "score": 1.0, "shown": true}]}',
        '{"schema_version": 1, "speakers": [{"label": "Them", "name": "A", "source": "user",'
        ' "score": 1.0, "shown": true}, {"label": "Them", "name": "B", "source": "user",'
        ' "score": 1.0, "shown": true}]}',
    ],
)
def test_speakers_json_rejects_malformed(text: str) -> None:
    with pytest.raises(ValueError):
        decode_speaker_names(text)


def test_a_plain_them_is_not_named_for_several_remote_attendees() -> None:
    names = name_speakers(["Them"], [who("Them", "Marcus")], ["Ana", "Marcus Webb", "Elena"])
    assert [(n.name, n.shown) for n in names] == [("Marcus Webb", False)]
