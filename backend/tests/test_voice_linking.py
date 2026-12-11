"""Clustering local speakers into voices, and the per-chunk cache codec."""

from minutes.domain.voices import ChunkVoices, LocalTurn
from minutes.formats.speaker_cache_json import decode_speaker_cache, encode_speaker_cache
from minutes.formats.speech_json import decode_diarization, decode_embedding
from minutes.voices.linking import LocalSpeaker, link_voices, normalized


def unit(*xs: float) -> tuple[float, ...]:
    return tuple(normalized(xs))


def test_close_voices_in_different_files_merge() -> None:
    items = [
        LocalSpeaker("a", unit(1, 0.1), 10),
        LocalSpeaker("a", unit(0, 1), 10),
        LocalSpeaker("b", unit(1, 0.2), 10),
        LocalSpeaker("b", unit(0.1, 1), 10),
    ]
    assert link_voices(items) == [0, 1, 0, 1]


def test_two_speakers_of_one_file_never_merge() -> None:
    items = [LocalSpeaker("a", unit(1, 0), 10), LocalSpeaker("a", unit(1, 0.01), 10)]
    assert link_voices(items) == [0, 1]


def test_distant_voices_stay_apart() -> None:
    items = [LocalSpeaker("a", unit(1, 0), 10), LocalSpeaker("b", unit(1, 1.1), 10)]
    assert link_voices(items) == [0, 1]  # cosine about 0.67, under SAME_VOICE


def test_a_speaker_without_embedding_takes_the_only_free_voice_or_none() -> None:
    items = [
        LocalSpeaker("a", unit(1, 0), 10),
        LocalSpeaker("b", unit(0, 1), 10),
        LocalSpeaker("b", None, 1),  # voice 1 is in its file: voice 0 is the only one free
        LocalSpeaker("c", None, 1),  # both voices free: unknown
    ]
    assert link_voices(items) == [0, 1, 0, None]


def test_the_cache_round_trips_in_diarize_py_form() -> None:
    text = (
        '{"turns": [{"start": 0.5, "end": 3.25, "speaker": 0}, '
        '{"start": 4.0, "end": 9.0, "speaker": "SPEAKER_1"}], '
        '"embeddings": {"0": [0.6, 0.8]}, "seconds": {"0": 2.75, "SPEAKER_1": 5.0}}'
    )
    voices = decode_speaker_cache(text)
    assert voices == ChunkVoices(
        (LocalTurn(0.5, 3.25, 0), LocalTurn(4.0, 9.0, "SPEAKER_1")),
        {"0": (0.6, 0.8)},
        {"0": 2.75, "SPEAKER_1": 5.0},
    )
    assert encode_speaker_cache(voices) == text


def test_speech_output_is_read_after_its_progress_lines() -> None:
    output = 'Loading...\n{"segments": [{"start": 1, "end": 2.5, "speaker": 3, "x": 1}]}'
    assert decode_diarization(output) == [LocalTurn(1, 2.5, 3)]
    assert decode_embedding('{"embedding": [1, 2]}') == [1, 2]
