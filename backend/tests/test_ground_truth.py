from dataclasses import replace
from datetime import date

from minutes.domain.script import ActionItem, Decision, MeetingScript, Participant, ScriptNote
from minutes.fixtures.ground_truth import normalize, problems


def test_sample_script_has_no_problems(script: MeetingScript) -> None:
    assert problems(script) == []


def test_normalize_ignores_case_accents_and_punctuation() -> None:
    assert normalize("Fechado, ENTÃO:  lançamos!") == "fechado entao lancamos"


def test_quote_must_be_in_its_turn(script: MeetingScript) -> None:
    moved = replace(script, decisions=(Decision("x", "t1", "lançamos na sexta"),))
    assert problems(moved) == [
        "decision 'x': quote 'lançamos na sexta' is not in the text of turn t1"
    ]


def test_invented_quote_is_caught(script: MeetingScript) -> None:
    item = replace(script.action_items[0], quote="eu faço o deploy amanhã")
    assert "is not in the text of turn t2" in problems(replace(script, action_items=(item,)))[0]


def test_unknown_references(script: MeetingScript) -> None:
    broken = replace(
        script,
        you="zoe",
        notes=(ScriptNote("t9", "n"),),
        action_items=(ActionItem("carla", "x", None, "t2", "testes de pagamento"),),
    )
    found = problems(broken)
    assert "you='zoe' is not a participant" in found
    assert "note 'n': unknown turn 't9'" in found
    assert "action item 'x': owner 'carla' is not a participant" in found


def test_due_before_meeting(script: MeetingScript) -> None:
    item = replace(script.action_items[0], due=date(2026, 11, 1))
    assert "is before the meeting" in problems(replace(script, action_items=(item,)))[0]


def test_turn_ids_speakers_and_overlap(script: MeetingScript) -> None:
    turns = (
        replace(script.turns[0], id="t2", overlaps_previous=True),
        replace(script.turns[1], id="t2"),
    )
    found = problems(
        replace(
            script,
            turns=turns,
            participants=(*script.participants, Participant("caio", "Caio", "PM")),
            decisions=(),
            action_items=(),
            notes=(),
        )
    )
    assert "turn id 't2' is used twice" in found
    assert "turn #1 has id 't2'; ids must be t1, t2, ... in order" in found
    assert "the first turn cannot overlap a previous one" in found
    assert "participant 'caio' never speaks" in found
