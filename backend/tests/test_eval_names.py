"""Who each transcript label really is, and how the names given to labels score."""

from dataclasses import replace
from datetime import date

from minutes.domain.script import MeetingKind, MeetingScript, Participant, ScriptTurn
from minutes.domain.speaker import Speaker
from minutes.domain.speakers import SpeakerName
from minutes.domain.transcript import Turn
from minutes.evals.names import label_people, score_names

SCRIPT = MeetingScript(
    id="x",
    kind=MeetingKind.GROUP,
    language="en",
    title="t",
    date=date(2026, 1, 1),
    topic="t",
    you="ana",
    participants=(
        Participant("ana", "Ana Lima", "r"),
        Participant("bob", "Bob Stone", "r"),
        Participant("cy", "Cy Park", "r"),
    ),
    turns=(
        ScriptTurn("t1", "ana", "shall we start with the budget"),
        ScriptTurn("t2", "bob", "yes the budget is ready for review"),
        ScriptTurn("t3", "cy", "I have a question about travel costs"),
        ScriptTurn("t4", "bob", "travel is in the second sheet"),
    ),
    notes=(),
    decisions=(),
    action_items=(),
)
ONE, TWO = Speaker.them(1), Speaker.them(2)
TRANSCRIPT = [
    Turn(0, Speaker.you(), "Shall we start with the budget?"),
    Turn(3_000, ONE, "Yes, the budget is ready for review."),
    Turn(6_000, TWO, "I have a question about travel costs."),
    Turn(9_000, TWO, "Travel is in the second sheet."),  # Bob under Cy's label
]


def test_a_label_belongs_to_whoever_fills_most_of_its_lines() -> None:
    assert label_people(SCRIPT, TRANSCRIPT) == {
        "Them (Speaker 1)": "Bob Stone",
        "Them (Speaker 2)": "Cy Park",  # 7 of Cy's words against 6 of Bob's
    }


def test_names_score_accuracy_and_precision() -> None:
    names = [
        SpeakerName("Them (Speaker 1)", "Bob", "inferred", 0.95, True),  # first name is enough
        SpeakerName("Them (Speaker 2)", "Bob Stone", "inferred", 0.6, False),  # wrong, hidden
    ]
    score, named = score_names(SCRIPT, TRANSCRIPT, names)
    assert (score.labels, score.shown, score.right) == (2, 1, 1)
    assert score.accuracy == 0.5 and score.precision == 1.0
    assert [n.right for n in named] == [True, False]


def test_unnamed_labels_count_against_accuracy_only() -> None:
    score, _ = score_names(SCRIPT, TRANSCRIPT, [])
    assert (score.labels, score.shown, score.right) == (2, 0, 0)
    assert score.accuracy == 0 and score.precision is None


def test_a_first_name_two_people_share_is_not_right() -> None:
    twins = replace(
        SCRIPT,
        participants=(
            Participant("ana", "Ana Lima", "r"),
            Participant("bob", "Bob Stone", "r"),
            Participant("cy", "Bob Park", "r"),
        ),
    )
    names = [
        SpeakerName("Them (Speaker 1)", "Bob", "inferred", 0.9, True),  # which Bob?
        SpeakerName("Them (Speaker 2)", "Bob Park", "inferred", 0.9, True),
    ]
    score, named = score_names(twins, TRANSCRIPT, names)
    assert [n.right for n in named] == [False, True]
    assert (score.shown, score.right) == (2, 1)
