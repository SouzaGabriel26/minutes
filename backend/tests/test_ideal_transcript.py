from dataclasses import replace

from minutes.domain.script import MeetingScript, Participant, ScriptTurn
from minutes.domain.speaker import Speaker
from minutes.evals.ideal_transcript import MS_PER_WORD, PAUSE_MS, ideal_files
from minutes.formats.notes_md import decode_notes
from minutes.formats.transcript_md import decode_transcript


def test_one_remote_voice_is_plain_them(script: MeetingScript) -> None:
    transcript, notes = ideal_files(script)
    title, _, turns = decode_transcript(transcript)
    assert title == script.title
    assert [t.speaker for t in turns] == [Speaker.you(), Speaker.them(), Speaker.you()]
    assert [t.text for t in turns] == [t.text for t in script.turns]
    # t1 has 5 words; t2 starts after it and a pause (the file keeps whole seconds).
    assert turns[1].start_ms == (5 * MS_PER_WORD + PAUSE_MS) // 1000 * 1000
    assert decode_notes(notes)[1][0].text == "lançamento sexta 20/11"


def test_remote_voices_are_numbered_by_first_turn(script: MeetingScript) -> None:
    group = replace(
        script,
        participants=(*script.participants, Participant("carla", "Carla Dias", "Designer")),
        turns=(
            ScriptTurn("t1", "carla", "Oi."),
            ScriptTurn("t2", "bruno", "Oi."),
            ScriptTurn("t3", "carla", "Vamos."),
        ),
        notes=(),
    )
    _, _, turns = decode_transcript(ideal_files(group)[0])
    assert [t.speaker for t in turns] == [Speaker.them(1), Speaker.them(2), Speaker.them(1)]


def test_note_is_timed_at_the_end_of_its_turn(script: MeetingScript) -> None:
    # Turns of 5, 11 and 7 words: the note follows the end of the third.
    end_ms = (5 + 11 + 7) * MS_PER_WORD + 2 * PAUSE_MS
    note = decode_notes(ideal_files(script)[1])[1][0]
    assert note.at_ms == end_ms // 1000 * 1000
