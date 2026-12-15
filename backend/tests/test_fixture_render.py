import json
import wave
from array import array
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from minutes.cli import app
from minutes.domain.audio import Channel
from minutes.domain.script import MeetingScript, Participant, ScriptTurn
from minutes.fixtures.render import (
    ECHO_DELAY_MS,
    LEAD_IN_MS,
    MIN_HEARD_MS,
    OVERLAP_MS,
    PAUSE_MS,
    SAMPLES_PER_MS,
    TAIL_MS,
    RenderError,
    Variant,
    assign_voices,
    chunk_starts,
    place_turns,
    render,
    trim,
    write_meeting,
)
from minutes.formats.audio_names import parse_chunk_filename
from minutes.formats.meta_json import decode_meta
from minutes.formats.notes_md import decode_notes
from minutes.formats.script_json import decode_script, encode_script
from minutes.ports.speech import SpeechError, Voice

PT_VOICES = [
    Voice("Luciana", "pt_BR"),
    Voice("Eddy (Portuguese (Brazil))", "pt_BR"),
    Voice("Eddy (English (US))", "en_US"),
    Voice("Bubbles", "pt_BR"),
    Voice("Joana", "pt_PT"),
]

SILENT_PAD = 50 * SAMPLES_PER_MS  # `say` output starts and ends with near-silence
MS_PER_CHAR = 40
LOUD = 8000


class FakeSay:
    """A square wave as long as the text (MS_PER_CHAR per character), padded with
    silence like `say` output."""

    def __init__(self, voices: list[Voice] = PT_VOICES) -> None:
        self._voices = voices
        self.spoken: list[tuple[str, str]] = []

    def voices(self) -> list[Voice]:
        return self._voices

    def synthesize(self, text: str, voice: Voice) -> array:
        self.spoken.append((voice.name, text))
        n = len(text) * MS_PER_CHAR * SAMPLES_PER_MS
        tone = array("h", (LOUD if (i // 8) % 2 else -LOUD for i in range(n)))
        return array("h", bytes(2 * SILENT_PAD)) + tone + array("h", bytes(2 * SILENT_PAD))


def test_assign_voices_picks_distinct_voices_of_the_language(script: MeetingScript) -> None:
    voices = assign_voices(script, PT_VOICES)
    # Luciana is preferred, then Brazilian voices; English Eddy and Bubbles are skipped.
    assert voices == {
        "ana": Voice("Luciana", "pt_BR"),
        "bruno": Voice("Eddy (Portuguese (Brazil))", "pt_BR"),
    }


def test_assign_voices_counts_variants_of_one_voice_once(script: MeetingScript) -> None:
    eddies = [
        Voice("Eddy (Portuguese (Brazil))", "pt_BR"),
        Voice("Eddy (Portuguese (Portugal))", "pt_PT"),
    ]
    with pytest.raises(RenderError, match="needs 2 pt voices, found 1"):
        assign_voices(script, eddies)


def test_trim_drops_leading_and_trailing_silence() -> None:
    assert trim(array("h", [0, 5, 3000, 0, -4000, 10, 0])) == array("h", [3000, 0, -4000])
    assert trim(array("h", [0, 1, 0])) == array("h")


def test_place_turns_pauses_between_turns_and_overlaps_interruptions() -> None:
    turns = (
        ScriptTurn("t1", "a", "x"),
        ScriptTurn("t2", "b", "x"),
        ScriptTurn("t3", "a", "x", overlaps_previous=True),
        ScriptTurn("t4", "b", "x"),
    )
    t1, t2, t3, t4 = place_turns(turns, [2000, 5000, 4000, 1000])
    assert (t1.start_ms, t1.end_ms) == (LEAD_IN_MS, LEAD_IN_MS + 2000)
    assert PAUSE_MS[0] <= t2.start_ms - t1.end_ms <= PAUSE_MS[1]
    assert t3.start_ms == t2.end_ms - OVERLAP_MS  # interrupts t2
    assert t3.end_ms > t2.end_ms
    # t4 waits for the interruption, which ends last, not for t2.
    assert PAUSE_MS[0] <= t4.start_ms - t3.end_ms <= PAUSE_MS[1]


def test_short_turn_is_heard_before_it_is_interrupted() -> None:
    turns = (ScriptTurn("t1", "a", "x"), ScriptTurn("t2", "b", "x", overlaps_previous=True))
    t1, t2 = place_turns(turns, [1000, 1000])
    assert t2.start_ms == t1.start_ms + MIN_HEARD_MS
    t1, t2 = place_turns(turns, [300, 1000])
    assert t2.start_ms == t1.end_ms


def test_place_turns_is_reproducible() -> None:
    turns = tuple(ScriptTurn(f"t{i}", "a", "x") for i in range(1, 6))
    assert place_turns(turns, [100] * 5, seed=3) == place_turns(turns, [100] * 5, seed=3)


def test_chunk_starts_never_cut_inside_speech() -> None:
    assert chunk_starts([], total_ms=25, chunk_ms=10) == [0, 10, 20]
    assert chunk_starts([(8, 13)], total_ms=25, chunk_ms=10) == [0, 13, 23]
    # Overlapping speech on one channel: wait for both to end.
    assert chunk_starts([(8, 12), (11, 15)], total_ms=25, chunk_ms=10) == [0, 15]
    assert chunk_starts([(0, 30)], total_ms=30, chunk_ms=10) == [0]


def test_render_puts_you_on_the_mic_and_the_rest_on_system_audio(
    script: MeetingScript,
) -> None:
    say = FakeSay()
    out = render(script, say, Variant.HEADSET)
    assert [name for name, _ in say.spoken] == ["Luciana", "Eddy (Portuguese (Brazil))", "Luciana"]
    me, them = out.audio[Channel.ME], out.audio[Channel.THEM]
    assert len(me) == len(them)
    for turn in out.script.turns:
        assert turn.start_ms is not None and turn.end_ms is not None
        # Times are the speech itself: the silent padding was trimmed.
        assert turn.end_ms - turn.start_ms == len(turn.text) * MS_PER_CHAR
        mid = (turn.start_ms + turn.end_ms) // 2 * SAMPLES_PER_MS
        loud, quiet = (me, them) if turn.speaker == "ana" else (them, me)
        assert abs(loud[mid]) > LOUD // 2
        if turn.id == "t1":  # t2 and t3 overlap, so only t1 has a quiet side
            assert abs(quiet[mid]) < LOUD // 10  # mic noise only, no echo with a headset
    last_end = max(t.end_ms or 0 for t in out.script.turns)
    assert len(me) == (last_end + TAIL_MS) * SAMPLES_PER_MS


def test_speakers_variant_leaks_system_audio_into_the_mic(script: MeetingScript) -> None:
    headset = render(script, FakeSay(), Variant.HEADSET)
    speakers = render(script, FakeSay(), Variant.SPEAKERS)
    bruno = next(t for t in speakers.script.turns if t.speaker == "bruno")
    assert bruno.start_ms is not None
    at = (bruno.start_ms + ECHO_DELAY_MS + 50) * SAMPLES_PER_MS
    assert abs(headset.audio[Channel.ME][at]) < 200
    assert abs(speakers.audio[Channel.ME][at]) > 1000
    assert speakers.audio[Channel.THEM] == headset.audio[Channel.THEM]


def test_overlapping_turns_are_mixed_on_their_channels(script: MeetingScript) -> None:
    out = render(script, FakeSay(), Variant.HEADSET)
    t2, t3 = out.script.turns[1], out.script.turns[2]
    assert t3.overlaps_previous and t2.end_ms is not None and t3.start_ms is not None
    assert t3.start_ms < t2.end_ms
    both = (t3.start_ms + t2.end_ms) // 2 * SAMPLES_PER_MS
    assert abs(out.audio[Channel.ME][both]) > LOUD // 2
    assert abs(out.audio[Channel.THEM][both]) > LOUD // 2


def test_write_meeting_looks_like_a_recording(script: MeetingScript, tmp_path: Path) -> None:
    rendered = render(script, FakeSay(), Variant.HEADSET)
    folder = tmp_path / "headset" / script.id
    folder.parent.mkdir()
    write_meeting(rendered, folder, chunk_ms=3_000)

    meeting = decode_meta((folder / "meta.json").read_text(encoding="utf-8"))
    assert meeting.title == script.title and meeting.language == "pt"
    assert meeting.started_at.date() == script.date
    assert meeting.ended_at is not None
    you = next(p.name for p in script.participants if p.id == script.you)
    assert meeting.attendees[0] == you
    assert sorted(meeting.attendees) == sorted(p.name for p in script.participants)

    title, notes = decode_notes((folder / "notes.md").read_text(encoding="utf-8"))
    t3 = rendered.script.turns[2]
    assert title == script.title
    assert [(n.at_ms, n.text) for n in notes] == [
        (t3.end_ms // 1000 * 1000, "lançamento sexta 20/11")  # notes.md keeps whole seconds
    ]

    truth = decode_script((folder / "script.json").read_text(encoding="utf-8"))
    assert truth == rendered.script
    assert truth.decisions == script.decisions

    files = sorted((folder / "audio").iterdir())
    chunks = [parse_chunk_filename(f.name) for f in files]
    assert {c.channel for c in chunks} == {Channel.ME, Channel.THEM}
    for channel, samples in rendered.audio.items():
        mine = sorted(
            (c.offset_ms, f) for c, f in zip(chunks, files, strict=True) if c.channel is channel
        )
        assert mine[0][0] == 0
        assert len(mine) > 1  # split with the short test chunk length
        joined = array("h")
        for _, path in mine:
            with wave.open(str(path)) as w:
                assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16_000)
                joined.frombytes(w.readframes(w.getnframes()))
        assert joined == samples
    assert not list(tmp_path.glob("headset/.*"))  # no temp folder left behind


def test_write_meeting_replaces_a_previous_rendering(script: MeetingScript, tmp_path: Path) -> None:
    folder = tmp_path / script.id
    (folder / "audio").mkdir(parents=True)
    (folder / "audio" / "me.999999.wav").write_bytes(b"old")
    write_meeting(render(script, FakeSay(), Variant.HEADSET), folder)
    assert not (folder / "audio" / "me.999999.wav").exists()
    assert (folder / "audio" / "me.0.wav").exists()


def _write_script(script: MeetingScript, root: Path) -> None:
    (root / script.id).mkdir(parents=True)
    (root / script.id / "script.json").write_text(encode_script(script), encoding="utf-8")


def test_render_command_writes_both_variants(
    script: MeetingScript, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_script(script, tmp_path / "scripts")
    monkeypatch.setattr("minutes.fixtures.cli.MacOSSay", FakeSay)
    result = CliRunner().invoke(
        app,
        ["fixtures", "render", "--dir", str(tmp_path / "scripts"), "--out", str(tmp_path / "out")],
    )
    assert result.exit_code == 0, result.output
    assert "STATUS Rendering sample-pt (headset)" in result.output
    for variant in ("headset", "speakers"):
        saved = json.loads((tmp_path / "out" / variant / script.id / "script.json").read_text())
        assert all("start_ms" in t for t in saved["turns"])


def test_render_command_reports_missing_voices(
    script: MeetingScript, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = replace(
        script,
        participants=(*script.participants, Participant("caio", "Caio", "PM")),
        turns=(*script.turns, ScriptTurn("t4", "caio", "Combinado.")),
    )
    _write_script(group, tmp_path / "scripts")
    monkeypatch.setattr("minutes.fixtures.cli.MacOSSay", lambda: FakeSay(PT_VOICES[:1]))
    result = CliRunner().invoke(
        app,
        ["fixtures", "render", "--dir", str(tmp_path / "scripts"), "--out", str(tmp_path / "out")],
    )
    assert result.exit_code == 1
    assert "needs 3 pt voices, found 1" in result.output
    assert not (tmp_path / "out" / "headset" / script.id).exists()


def test_render_command_without_say(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class NoSay(FakeSay):
        def voices(self) -> list[Voice]:
            raise SpeechError("'say' not found: rendering fixture audio needs macOS")

    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "script.json").write_text("{}")
    monkeypatch.setattr("minutes.fixtures.cli.MacOSSay", NoSay)
    result = CliRunner().invoke(app, ["fixtures", "render", "--dir", str(tmp_path)])
    assert result.exit_code == 1
    assert "needs macOS" in result.output


def test_render_command_rejects_a_broken_script(
    script: MeetingScript, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = replace(script, turns=(*script.turns, ScriptTurn("t4", "nobody", "oi")))
    _write_script(broken, tmp_path / "scripts")
    monkeypatch.setattr("minutes.fixtures.cli.MacOSSay", FakeSay)
    result = CliRunner().invoke(
        app,
        ["fixtures", "render", "--dir", str(tmp_path / "scripts"), "--out", str(tmp_path / "out")],
    )
    assert result.exit_code == 1
    assert "'nobody' is not a participant" in result.output


def test_assign_voices_prefers_the_scripts_accent(script: MeetingScript) -> None:
    voices = [Voice("Joana", "pt_PT"), Voice("Flo (Portuguese (Brazil))", "pt_BR")]
    assert [v.locale for v in assign_voices(script, voices).values()] == ["pt_BR", "pt_PT"]
