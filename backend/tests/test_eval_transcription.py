from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from minutes.domain.evaluation import Summary
from minutes.domain.meeting import Meeting
from minutes.domain.script import MeetingScript
from minutes.domain.speaker import Speaker
from minutes.domain.transcript import Turn
from minutes.evals.transcription import (
    AttendeeList,
    FixtureError,
    compare,
    prepare,
    run_fixture,
    score,
    summarize,
    tolerance,
)
from minutes.fixtures.render import attendees_of
from minutes.formats.meta_json import decode_meta, encode_meta
from minutes.formats.script_json import encode_script
from minutes.formats.transcript_md import encode_transcript

STARTED = datetime(2026, 11, 16, 14, tzinfo=UTC)


def timed(script: MeetingScript) -> MeetingScript:
    spans = [(1_500, 4_000), (4_500, 9_000), (8_000, 11_000)]
    return replace(
        script,
        turns=tuple(
            replace(t, start_ms=a, end_ms=b) for t, (a, b) in zip(script.turns, spans, strict=True)
        ),
    )


def rendered(folder: Path, script: MeetingScript) -> Path:
    (folder / "audio").mkdir(parents=True)
    (folder / "audio" / "me.0.wav").write_bytes(b"mic")
    (folder / "audio" / "them.0.wav").write_bytes(b"system")
    (folder / "script.json").write_text(encode_script(timed(script)), encoding="utf-8")
    meeting = Meeting("Sync", STARTED, "pt", STARTED + timedelta(seconds=13))
    (folder / "meta.json").write_text(encode_meta(meeting), encoding="utf-8")
    return folder


PERFECT = [
    Turn(1_000, Speaker.you(), "Bruno, conseguimos lançar na sexta?"),
    Turn(4_000, Speaker.them(1), "Acho que sim. Eu termino os testes de pagamento até quinta."),
    Turn(8_000, Speaker.you(), "Fechado, então: lançamos na sexta, dia vinte."),
]


class FakeTranscriber:
    """Writes a fixed transcript, like transcribe.sh would."""

    def __init__(self, turns: list[Turn]) -> None:
        self.turns = turns
        self.calls: list[tuple[Path, str]] = []

    def transcribe(self, folder: Path, language: str) -> None:
        self.calls.append((folder, language))
        text = encode_transcript("Sync", STARTED, self.turns)
        (folder / "transcript.md").write_text(text, encoding="utf-8")


def clock(*times: float):
    it = iter(times)
    return lambda: next(it)


def test_perfect_transcript(tmp_path: Path, script: MeetingScript) -> None:
    source = rendered(tmp_path / "src", script)
    fake = FakeTranscriber(PERFECT)
    result = run_fixture(fake, source, tmp_path / "work", clock=clock(10.0, 16.5))
    assert fake.calls == [(tmp_path / "work", "pt")]
    m = result.metrics()
    assert m["wer"] == 0 and m["speaker_accuracy"] == 1
    assert m["seconds"] == 6.5
    assert m["realtime_factor"] == pytest.approx(6.5 / 13)
    assert not (source / "transcript.md").exists()  # the rendering is never touched
    # A rendering without attendees gets the script's in its work copy.
    work = decode_meta((tmp_path / "work" / "meta.json").read_text(encoding="utf-8"))
    assert work.attendees == attendees_of(script)
    assert decode_meta((source / "meta.json").read_text(encoding="utf-8")).attendees == ()


def test_errors_are_counted_per_channel(script: MeetingScript) -> None:
    transcript = [*PERFECT[:2], Turn(8_000, Speaker.you(), "Fechado, lançamos na sexta.")]
    result = score(timed(script), transcript, 1.0, 13.0)
    assert result.them.errors == 0
    assert result.you.deletions == 3  # "então", "dia vinte"
    assert result.metrics()["wer"] == pytest.approx(3 / result.both.reference)


def test_prepare_copies_the_unprocessed_microphone(tmp_path: Path, script: MeetingScript) -> None:
    source = rendered(tmp_path / "src", script)
    # An earlier transcribe.sh in place: echo-cancelled mic, original kept, outputs left.
    (source / "audio" / "original").mkdir()
    (source / "audio" / "original" / "me.0.wav").write_bytes(b"raw mic")
    (source / "audio" / "me.0.json").write_text("{}")
    (source / "transcript.md").write_text("old")
    prepare(source, tmp_path / "work")
    assert (tmp_path / "work" / "audio" / "me.0.wav").read_bytes() == b"raw mic"
    assert sorted(p.name for p in (tmp_path / "work" / "audio").iterdir()) == [
        "me.0.wav",
        "them.0.wav",
    ]
    assert not (tmp_path / "work" / "transcript.md").exists()


def test_a_fixture_without_audio_is_refused(tmp_path: Path, script: MeetingScript) -> None:
    source = rendered(tmp_path / "src", script)
    for wav in (source / "audio").glob("*.wav"):
        wav.unlink()
    with pytest.raises(FixtureError, match="render it again"):
        run_fixture(FakeTranscriber(PERFECT), source, tmp_path / "work")


def test_a_script_without_times_is_refused(tmp_path: Path, script: MeetingScript) -> None:
    source = rendered(tmp_path / "src", script)
    (source / "script.json").write_text(encode_script(script), encoding="utf-8")
    with pytest.raises(FixtureError, match="no turn times"):
        run_fixture(FakeTranscriber(PERFECT), source, tmp_path / "work")


def test_summaries_add_aggregates_and_spread(script: MeetingScript) -> None:
    good = score(timed(script), PERFECT, 2.0, 13.0)
    worse = score(timed(script), PERFECT[:2], 4.0, 13.0)  # last turn lost
    runs = [
        {"headset/a": good, "speakers/a": good},
        {"headset/a": good, "speakers/a": worse},
    ]
    out = summarize(runs)
    assert list(out) == ["headset/a", "speakers/a", "all", "headset", "speakers"]
    assert out["headset/a"].spread["wer"] == 0
    assert out["speakers/a"].spread["wer"] == pytest.approx(worse.metrics()["wer"])
    # The aggregate adds the counts of both fixtures before dividing.
    words = good.both.reference
    assert out["all"].runs[1]["wer"] == pytest.approx(worse.both.errors / (2 * words))
    assert out["all"].runs[1]["seconds"] == 6.0
    # Every wrong turn has one cause, as a share of all turns, in fixtures and aggregates.
    causes = ("missing_turn", "wrong_side", "shared_line", "split_voice", "merged_voices")
    for metrics in (worse.metrics(), out["all"].runs[1], out["all"].runs[0]):
        wrong = 1 - metrics["speaker_accuracy"]
        assert sum(metrics[c] for c in causes) == pytest.approx(wrong)


def test_tolerance_is_the_spread_with_a_floor() -> None:
    steady = Summary(({"wer": 0.10, "seconds": 100.0}, {"wer": 0.10, "seconds": 100.0}))
    noisy = Summary(({"wer": 0.10, "seconds": 100.0}, {"wer": 0.14, "seconds": 160.0}))
    assert tolerance("wer", steady) == 0.005
    assert tolerance("wer", noisy) == pytest.approx(0.04)
    assert tolerance("seconds", steady) == 25.0
    assert tolerance("seconds", noisy) == 60.0
    assert tolerance("seconds", Summary(({"seconds": 1.0},))) == 2.0


def test_compare_flags_only_changes_beyond_tolerance() -> None:
    reference = {"all": Summary(({"wer": 0.10, "speaker_accuracy": 0.90},))}
    current = {
        "all": Summary(({"wer": 0.103, "speaker_accuracy": 0.80},)),
        "new": Summary(({"wer": 0.5, "speaker_accuracy": 0.5},)),
    }
    verdicts = {c.metric: c.verdict for c in compare(current, reference)}
    assert verdicts == {"wer": "same", "speaker_accuracy": "worse"}
    better = {"all": Summary(({"wer": 0.05, "speaker_accuracy": 0.95},))}
    assert {c.verdict for c in compare(better, reference)} == {"better"}
    # "all" over other fixtures than the reference's is not compared.
    reference["headset/a"] = Summary(({"wer": 0.1},))
    assert all(c.key != "all" for c in compare(current, reference))


@pytest.mark.parametrize(
    ("how", "expected"),
    [
        (AttendeeList.EXACT, ("Ana", "Bruno", "Carla")),
        (AttendeeList.ONE_SHORT, ("Ana", "Bruno")),
        (AttendeeList.ONE_EXTRA, ("Ana", "Bruno", "Carla", "Somebody Else")),
        (AttendeeList.NONE, ()),
    ],
)
def test_the_pipeline_can_be_given_a_wrong_attendee_list(
    tmp_path: Path, script: MeetingScript, how: AttendeeList, expected: tuple[str, ...]
) -> None:
    source = rendered(tmp_path / "src", script)
    meta = source / "meta.json"
    meeting = decode_meta(meta.read_text(encoding="utf-8"))
    meta.write_text(encode_meta(replace(meeting, attendees=("Ana", "Bruno", "Carla"))), "utf-8")
    run_fixture(FakeTranscriber(PERFECT), source, tmp_path / "work", attendees=how)
    copy = decode_meta((tmp_path / "work" / "meta.json").read_text(encoding="utf-8"))
    assert copy.attendees == expected
    # The rendered fixture itself is never touched.
    assert len(decode_meta(meta.read_text(encoding="utf-8")).attendees) == 3
