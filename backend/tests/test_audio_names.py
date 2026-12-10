import pytest

from minutes.domain.audio import AudioChunk, Channel
from minutes.formats.audio_names import chunk_sort_key, chunk_stem, parse_chunk_filename


@pytest.mark.parametrize(
    ("name", "chunk"),
    [
        ("me.0.wav", AudioChunk(Channel.ME, 0)),
        ("them.95000.wav", AudioChunk(Channel.THEM, 95000)),
        ("them.5000.json", AudioChunk(Channel.THEM, 5000)),
    ],
)
def test_parse_chunk_filename(name: str, chunk: AudioChunk) -> None:
    assert parse_chunk_filename(name) == chunk
    assert chunk_stem(chunk) == name.rsplit(".", 1)[0]


@pytest.mark.parametrize(
    "name",
    [
        "them.5000.wav.broken",
        "you.5.wav",
        "me.wav",
        "me.-5.wav",
        "me.5.mp3",
        "me.5x.wav",
        "",
        "me.005.wav",
        "me.00.wav",
        "me.\u0665.wav",
    ],
)
def test_parse_chunk_filename_rejects(name: str) -> None:
    with pytest.raises(ValueError):
        parse_chunk_filename(name)


def test_chunks_sort_by_numeric_offset() -> None:
    names = ["them.40000.wav", "me.300000.wav", "them.5000.wav", "me.0.wav"]
    ordered = sorted((parse_chunk_filename(n) for n in names), key=chunk_sort_key)
    assert [chunk_stem(c) for c in ordered] == ["me.0", "me.300000", "them.5000", "them.40000"]
    assert sorted(names)[-2:] != ["them.5000.wav", "them.40000.wav"]  # text order is wrong
