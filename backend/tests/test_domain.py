import pytest

from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.speaker import Speaker
from minutes.domain.transcript import Segment, VoiceTurn


@pytest.mark.parametrize("args", [("you", 1), ("them", 0), ("them", -1), ("bob", None)])
def test_speaker_rejects_invalid_number(args: tuple[str, int | None]) -> None:
    with pytest.raises(ValueError):
        Speaker(*args)  # type: ignore[arg-type]


def test_audio_chunk_rejects_negative_offset() -> None:
    with pytest.raises(ValueError):
        AudioChunk(Channel.ME, -1)


def test_segment_and_voice_turn_reject_end_before_start() -> None:
    with pytest.raises(ValueError):
        Segment(Channel.ME, 10, 5, "x")
    with pytest.raises(ValueError):
        VoiceTurn(10, 5, 1)
