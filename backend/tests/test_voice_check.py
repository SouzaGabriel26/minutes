"""The voice check: lines given to the wrong voice move to the one they sound like."""

import json
import threading
import wave
from array import array
from collections.abc import Callable
from pathlib import Path

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.transcript import ChunkTranscript, Segment, VoiceTurn
from minutes.domain.voices import ChunkVoices, LocalTurn
from minutes.ports.voice_engine import VoiceEngineUnavailableError
from minutes.transcription.merge import voice_of
from minutes.voices.check import Line, check_voices, closest_voices, give_to

RATE = 16_000
CHUNK = AudioChunk(Channel.THEM, 300_000)
A, B = (1.0, 0.0), (0.0, 1.0)

# (start ms, end ms, who really speaks) from the chunk's start. The person is the
# sample value, so a wrongly cut line gets a different embedding.
LINES = [(0, 4_000, 1), (4_000, 9_000, 2), (9_000, 12_000, 1), (12_000, 12_300, 1)]
# The diarizer gave the third and fourth lines, person 1's, to voice 1 (person 2).
TURNS = [VoiceTurn(300_000, 304_000, 0), VoiceTurn(304_000, 312_300, 1)]


class Engine:
    def __init__(self, fail: Callable[[int], Exception | None] = lambda _: None) -> None:
        self.calls = 0
        self.fail = fail  # call number -> what it raises

    def available(self) -> bool:
        return True

    def diarize(self, wav: Path) -> list[LocalTurn]:
        raise AssertionError("the check never separates voices")

    def embed(self, wav: Path) -> list[float]:
        self.calls += 1
        if error := self.fail(self.calls):
            raise error
        with wave.open(str(wav)) as w:
            samples = array("h", w.readframes(w.getnframes()))
        ones = sum(s == 1 for s in samples) / len(samples)
        return [2 * ones, 2 * (1 - ones)]  # not unit length, like speech's


@pytest.fixture
def repo(tmp_path: Path) -> LocalFolderRepository:
    folder = tmp_path / "m"
    (folder / "audio").mkdir(parents=True)
    meta = {"title": "m", "startedAt": "2026-12-01T10:00:00Z", "language": "en"}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    samples = array("h")
    for start, end, person in LINES:
        samples.extend([person] * ((end - start) * RATE // 1000))
    with wave.open(str(folder / "audio" / "them.300000.wav"), "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        w.writeframes(samples.tobytes())
    repo = LocalFolderRepository(tmp_path)
    segments = tuple(
        Segment(Channel.THEM, 300_000 + a, 300_000 + b, f" line {a}") for a, b, _ in LINES
    )
    repo.save_chunk_transcript("m", CHUNK, ChunkTranscript("en", segments))
    repo.save_speaker_cache("m", CHUNK, ChunkVoices((LocalTurn(0.0, 4.0, 0),)))
    repo.save_voice_turns("m", TURNS)
    return repo


def test_a_line_moves_to_the_voice_it_sounds_like(repo: LocalFolderRepository) -> None:
    log: list[str] = []
    check_voices(repo, "m", Engine(), log.append, workers=1)
    assert repo.load_voice_turns("m") == [
        VoiceTurn(300_000, 304_000, 0),
        VoiceTurn(304_000, 309_000, 1),
        VoiceTurn(309_000, 312_000, 0),
        VoiceTurn(312_000, 312_300, 1),  # 300 ms: too short to judge, so it stays
    ]
    assert log == [
        "STATUS Checking voices (1/1)",
        "Voice check: 1 of 3 lines moved to another voice",
    ]


def test_a_second_run_reads_the_embeddings_from_the_cache(repo: LocalFolderRepository) -> None:
    check_voices(repo, "m", Engine(), lambda _: None, workers=1)
    first = repo.load_voice_turns("m")
    repo.save_voice_turns("m", TURNS)  # what separation writes again from its own cache
    again = Engine()
    check_voices(repo, "m", again, lambda _: None, workers=1)
    assert again.calls == 0
    assert repo.load_voice_turns("m") == first


@pytest.mark.parametrize("stop", [VoiceEngineUnavailableError("no network"), SystemExit(143)])
def test_a_stopped_check_changes_no_label_and_keeps_its_work(
    repo: LocalFolderRepository, stop: BaseException
) -> None:
    def fail(call: int) -> BaseException | None:
        return stop if call == 3 else None

    try:
        check_voices(repo, "m", Engine(fail), lambda _: None, workers=1)  # type: ignore[arg-type]
    except SystemExit:
        pass
    assert repo.load_voice_turns("m") == TURNS
    again = Engine()
    check_voices(repo, "m", again, lambda _: None, workers=1)
    assert again.calls == 1  # only the line it had not reached


def test_a_line_without_an_embedding_keeps_its_voice(repo: LocalFolderRepository) -> None:
    log: list[str] = []
    check_voices(
        repo, "m", Engine(lambda n: ValueError("bad") if n == 3 else None), log.append, workers=1
    )
    assert repo.load_voice_turns("m") == TURNS
    assert "them.300000.wav: no voice for the line at 9000 ms (bad)" in log


def test_a_single_voice_is_not_checked(repo: LocalFolderRepository) -> None:
    repo.save_voice_turns("m", [VoiceTurn(300_000, 312_300, 0), VoiceTurn(312_300, 312_400, None)])
    engine = Engine()
    check_voices(repo, "m", engine, lambda _: None, workers=1)
    assert engine.calls == 0


def test_a_near_tie_does_not_move() -> None:
    near = (0.70, 0.7141)  # a hair closer to B
    lines = [Line(0, 20_000, A, 0), Line(20_000, 40_000, B, 1), Line(40_000, 41_000, near, 0)]
    assert closest_voices(lines) == [0, 1, 0]


def test_giving_a_stretch_to_a_voice_cuts_the_turns_around_it() -> None:
    turns = [VoiceTurn(0, 10_000, 0), VoiceTurn(4_000, 5_000, 1), VoiceTurn(6_000, 12_000, None)]
    assert give_to(turns, 3_000, 7_000, 2) == [
        VoiceTurn(0, 3_000, 0),
        VoiceTurn(3_000, 7_000, 2),
        VoiceTurn(7_000, 10_000, 0),
        VoiceTurn(7_000, 12_000, None),
    ]


def test_a_failed_line_is_not_asked_again(repo: LocalFolderRepository) -> None:
    check_voices(
        repo,
        "m",
        Engine(lambda n: ValueError("bad") if n == 2 else None),
        lambda _: None,
        workers=1,
    )
    again = Engine()
    check_voices(repo, "m", again, lambda _: None, workers=1)
    assert again.calls == 0


def test_music_and_whisper_loops_are_not_voices(repo: LocalFolderRepository) -> None:
    texts = ["[Music]", " so we go on", " (silence)", " hi"]
    segments = tuple(
        Segment(Channel.THEM, 300_000 + a, 300_000 + b, text)
        for (a, b, _), text in zip(LINES, texts, strict=True)
    )
    loop = tuple(Segment(Channel.THEM, 304_000 + n, 309_000 + n, " so we go on") for n in (10, 20))
    repo.save_chunk_transcript("m", CHUNK, ChunkTranscript("en", segments + loop))
    engine = Engine()
    check_voices(repo, "m", engine, lambda _: None, workers=1)
    assert engine.calls == 1  # the first "so we go on"; " hi" is too short
    assert repo.load_voice_turns("m") == TURNS


def test_a_moved_line_does_not_relabel_the_line_it_overlaps(repo: LocalFolderRepository) -> None:
    class LastLineIsPerson2(Engine):
        def embed(self, wav: Path) -> list[float]:
            embedding = super().embed(wav)
            return embedding if self.calls < 4 else list(B)

    # The third line moves to voice 0; its end covers most of the short fourth one.
    spans = [(0, 4_000), (4_000, 8_000), (9_000, 12_000), (11_400, 12_300)]
    segments = tuple(
        Segment(Channel.THEM, 300_000 + a, 300_000 + b, f" line {a}") for a, b in spans
    )
    repo.save_chunk_transcript("m", CHUNK, ChunkTranscript("en", segments))
    check_voices(repo, "m", LastLineIsPerson2(), lambda _: None, workers=1)
    turns = repo.load_voice_turns("m") or []
    assert voice_of(309_000, 312_000, turns) == 0
    assert voice_of(311_400, 312_300, turns) == 1


def test_several_at_once_give_the_same_voices(repo: LocalFolderRepository) -> None:
    check_voices(repo, "m", Engine(), lambda _: None, workers=1)
    one = repo.load_voice_turns("m"), repo.load_speaker_cache("m", CHUNK)
    repo.save_voice_turns("m", TURNS)
    repo.save_speaker_cache("m", CHUNK, ChunkVoices((LocalTurn(0.0, 4.0, 0),)))
    # Each waits for the others: this only ends if the three lines run side by side.
    together = threading.Barrier(3, timeout=10)

    class SideBySide(Engine):
        def embed(self, wav: Path) -> list[float]:
            together.wait()
            return super().embed(wav)

    check_voices(repo, "m", SideBySide(), lambda _: None, workers=3)
    assert (repo.load_voice_turns("m"), repo.load_speaker_cache("m", CHUNK)) == one
