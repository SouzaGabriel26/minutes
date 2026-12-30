"""audio/ahead.json, the record of what was transcribed during the recording."""

from pathlib import Path

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.domain.ahead import HeardAhead, HeardFile
from minutes.domain.audio import AudioChunk, Channel
from minutes.formats.ahead_json import decode_ahead, encode_ahead

AHEAD = HeardAhead(
    "m.bin",
    {
        AudioChunk(Channel.ME, 0): HeardFile(((0, 900),), 1280),
        AudioChunk(Channel.THEM, 5): HeardFile(()),
    },
)


def test_it_round_trips() -> None:
    assert decode_ahead(encode_ahead(AHEAD)) == AHEAD


@pytest.mark.parametrize(
    ("old", "new"),
    [("[0, 900]", "[0]"), ("me.0", "you.0"), ('"schema_version": 1', '"schema_version": 2')],
)
def test_an_odd_one_is_an_error(old: str, new: str) -> None:
    text = encode_ahead(AHEAD)
    assert old in text
    with pytest.raises(ValueError):
        decode_ahead(text.replace(old, new))


def test_the_folder_keeps_it_apart_from_whisper_output(tmp_path: Path) -> None:
    (tmp_path / "m" / "audio").mkdir(parents=True)
    (tmp_path / "m" / "meta.json").write_text("{}", "utf-8")
    repo = LocalFolderRepository(tmp_path)
    assert repo.load_heard_ahead("m") is None
    repo.save_heard_ahead("m", AHEAD)
    assert repo.load_heard_ahead("m") == AHEAD
    assert repo.transcribed_chunks("m") == ()
    repo.delete_heard_ahead("m")
    repo.delete_heard_ahead("m")
    assert repo.load_heard_ahead("m") is None
