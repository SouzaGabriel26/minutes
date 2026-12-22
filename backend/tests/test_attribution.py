from datetime import date

from minutes.domain.script import MeetingKind, MeetingScript, Participant, ScriptTurn
from minutes.domain.speaker import Speaker
from minutes.domain.transcript import Turn
from minutes.evals.attribution import attribute, heard_as

YOU, ONE, TWO = Speaker.you(), Speaker.them(1), Speaker.them(2)


def meeting(*turns: tuple[str, str, int, int]) -> MeetingScript:
    return MeetingScript(
        id="x",
        kind=MeetingKind.GROUP,
        language="en",
        title="t",
        date=date(2026, 1, 1),
        topic="t",
        you="ana",
        participants=(
            Participant("ana", "Ana", "r"),
            Participant("bob", "Bob", "r"),
            Participant("cy", "Cy", "r"),
        ),
        turns=tuple(
            ScriptTurn(f"t{i}", who, text, start_ms=start, end_ms=end)
            for i, (who, text, start, end) in enumerate(turns, start=1)
        ),
        notes=(),
        decisions=(),
        action_items=(),
    )


SCRIPT = meeting(
    ("ana", "shall we start with the budget", 1_500, 4_000),
    ("bob", "yes the budget is ready", 4_600, 7_000),
    ("cy", "I have a question about travel costs", 7_500, 10_000),
    ("bob", "travel is in the second sheet", 10_400, 13_000),
)


def test_maps_speaker_numbers_to_participants() -> None:
    # Voice separation numbered Cy first: the numbers are arbitrary.
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        Turn(4_000, TWO, "Yes, the budget is ready."),
        Turn(7_000, ONE, "I have a question about travel costs."),
        Turn(10_000, TWO, "Travel is in the second sheet."),
    ]
    result = attribute(SCRIPT, transcript)
    assert result.mapping == {"bob": TWO, "cy": ONE}
    assert (result.turns, result.correct, result.correct_side) == (4, 4, 4)


def test_a_line_under_the_wrong_voice_is_wrong() -> None:
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        Turn(4_000, ONE, "Yes, the budget is ready."),
        Turn(7_000, TWO, "I have a question about travel costs."),
        Turn(10_000, TWO, "Travel is in the second sheet."),
    ]
    result = attribute(SCRIPT, transcript)
    # One label per participant, the mapping that agrees with the most words:
    # Bob 5 on Speaker 1 + Cy 7 on Speaker 2 beats Bob 6 on Speaker 2 + Cy 0.
    assert result.mapping == {"bob": ONE, "cy": TWO}
    assert result.correct == 3  # Bob's second turn came out under Cy's voice
    assert result.correct_side == 4


def test_without_voice_separation_only_one_remote_participant_can_be_right() -> None:
    them = Speaker.them()
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        Turn(4_000, them, "Yes, the budget is ready."),
        Turn(7_000, them, "I have a question about travel costs."),
        Turn(10_000, them, "Travel is in the second sheet."),
    ]
    result = attribute(SCRIPT, transcript)
    assert result.mapping == {"bob": them}
    assert result.correct == 3


def test_echo_on_the_microphone_is_the_wrong_side() -> None:
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        Turn(4_000, YOU, "Yes, the budget is ready."),  # leaked echo, no remote line
        Turn(7_000, ONE, "I have a question about travel costs."),
        Turn(10_000, ONE, "Travel is in the second sheet."),
    ]
    result = attribute(SCRIPT, transcript)
    assert result.correct_side == 3


def test_crosstalk_picks_the_line_with_the_turns_words() -> None:
    script = meeting(
        ("bob", "the release has to slip one week", 1_500, 6_000),
        ("ana", "wait no we promised the client", 5_000, 8_000),
    )
    transcript = [
        Turn(1_000, ONE, "The release has to slip one week."),
        Turn(4_000, YOU, "Wait, no, we promised the client."),
    ]
    assert heard_as(script.turns[0], transcript) == ONE
    assert heard_as(script.turns[1], transcript) == YOU


def test_a_line_running_since_before_the_turn_counts() -> None:
    # merge.py joined two turns of the same voice into one line.
    transcript = [Turn(4_000, TWO, "Yes, the budget is ready. Travel is in the second sheet.")]
    assert heard_as(SCRIPT.turns[3], transcript) == TWO


def test_empty_transcript_gets_nothing_right() -> None:
    result = attribute(SCRIPT, [])
    assert (result.correct, result.correct_side, result.accuracy) == (0, 0, 0)


def test_a_lost_turn_is_not_attributed() -> None:
    # Cy's question never made it into the transcript; the nearby lines share no word.
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        Turn(4_000, TWO, "Yes, the budget is ready."),
        Turn(10_000, TWO, "Travel is in the second sheet."),
    ]
    assert heard_as(SCRIPT.turns[2], transcript) is None
    result = attribute(SCRIPT, transcript)
    assert (result.correct, result.correct_side) == (3, 3)


def causes(transcript: list[Turn]) -> dict[str, int]:
    return {k: v for k, v in attribute(SCRIPT, transcript).errors.items() if v}


def test_a_correct_transcript_has_no_error_causes() -> None:
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        Turn(4_000, ONE, "Yes, the budget is ready."),
        Turn(7_000, TWO, "I have a question about travel costs."),
        Turn(10_000, ONE, "Travel is in the second sheet."),
    ]
    assert causes(transcript) == {}


def test_a_voice_split_into_an_extra_label() -> None:
    three = Speaker.them(3)
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        Turn(4_000, ONE, "Yes, the budget is ready."),
        Turn(7_000, TWO, "I have a question about travel costs."),
        Turn(10_000, three, "Travel is in the second sheet."),  # Bob again, a new label
    ]
    assert causes(transcript) == {"split_voice": 1}


def test_two_people_merged_under_one_label() -> None:
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        Turn(4_000, ONE, "Yes, the budget is ready."),
        Turn(7_000, TWO, "I have a question about travel costs."),
        Turn(10_000, TWO, "Travel is in the second sheet."),  # Bob under Cy's label
    ]
    assert causes(transcript) == {"merged_voices": 1}


def test_one_line_holding_two_people() -> None:
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        # Bob and Cy joined into one line: only one of them can be right.
        Turn(4_000, ONE, "Yes, the budget is ready. I have a question about travel costs."),
        Turn(10_000, ONE, "Travel is in the second sheet."),
    ]
    assert causes(transcript) == {"shared_line": 1}


def test_missing_and_wrong_side_turns() -> None:
    transcript = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        Turn(4_000, YOU, "Yes, the budget is ready."),  # echo kept on the mic
        Turn(10_000, ONE, "Travel is in the second sheet."),
    ]
    # Cy's turn is nowhere.
    assert causes(transcript) == {"wrong_side": 1, "missing_turn": 1}


def test_every_wrong_turn_has_exactly_one_cause() -> None:
    transcript = [
        Turn(1_000, TWO, "Shall we start with the budget?"),
        Turn(4_000, ONE, "Yes, the budget is ready. I have a question about travel costs."),
        Turn(10_000, Speaker.them(3), "Travel is in the second sheet."),
    ]
    result = attribute(SCRIPT, transcript)
    assert sum(result.errors.values()) == result.turns - result.correct


def test_word_accuracy_does_not_depend_on_where_lines_break() -> None:
    one_line = [
        Turn(1_000, YOU, "Shall we start with the budget?"),
        # Cy's question landed on Bob's line: 7 of the 18 remote words.
        Turn(4_000, ONE, "Yes, the budget is ready. I have a question about travel costs."),
        Turn(10_000, ONE, "Travel is in the second sheet."),
    ]
    split = [
        one_line[0],
        Turn(4_000, ONE, "Yes, the budget is ready."),
        Turn(7_000, ONE, "I have a question about travel costs."),
        one_line[2],
    ]
    for transcript in (one_line, split):
        result = attribute(SCRIPT, transcript)
        assert (result.correct_words, result.words) == (11, 18)
    assert attribute(SCRIPT, one_line[:1]).word_accuracy == 1.0  # nothing heard: WER's error
