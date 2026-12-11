"""WAV header repair, on small hand-made files (never real recordings)."""

import struct
import wave
from array import array
from pathlib import Path

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.audio_prep.repair import repair_audio
from minutes.audio_prep.wav import HeaderRepair, read_samples, repair_header, write_samples
from minutes.domain.audio import AudioChunk, Channel

SAMPLES = array("h", range(-500, 500))


def make_meeting(root: Path, name: str) -> Path:
    folder = root / name
    folder.mkdir()
    meta = '{"title": "t", "startedAt": "2026-11-05T17:00:00Z", "language": "en"}'
    (folder / "meta.json").write_text(meta, encoding="utf-8")
    return folder


def wav_bytes(tmp_path: Path) -> bytes:
    path = tmp_path / "source.wav"
    write_samples(path, SAMPLES)
    return path.read_bytes()


def left_open(data: bytes) -> bytes:
    """What AVAudioFile leaves behind on a crash: both sizes still 0."""
    at = data.index(b"data")
    return (
        data[:4] + struct.pack("<I", 0) + data[8 : at + 4] + struct.pack("<I", 0) + data[at + 8 :]
    )


def frames(path: Path) -> int:
    with wave.open(str(path)) as w:
        return w.getnframes()


def test_repairs_a_file_left_open(tmp_path: Path) -> None:
    path = tmp_path / "me.0.wav"
    path.write_bytes(left_open(wav_bytes(tmp_path)))
    with pytest.raises(wave.Error):  # Python's reader can't even open it
        frames(path)

    assert repair_header(path) is HeaderRepair.REPAIRED
    assert read_samples(path) == SAMPLES
    assert path.read_bytes() == wav_bytes(tmp_path)  # both sizes, like a closed file
    assert repair_header(path) is None  # nothing left to do


def test_a_closed_file_is_left_alone(tmp_path: Path) -> None:
    path = tmp_path / "me.0.wav"
    path.write_bytes(wav_bytes(tmp_path))
    assert repair_header(path) is None
    assert path.read_bytes() == wav_bytes(tmp_path)


def test_drops_a_half_written_last_sample(tmp_path: Path) -> None:
    path = tmp_path / "me.0.wav"
    path.write_bytes(left_open(wav_bytes(tmp_path)) + b"\x01")
    assert repair_header(path) is HeaderRepair.REPAIRED
    assert read_samples(path) == SAMPLES


def test_finds_the_data_chunk_after_other_chunks(tmp_path: Path) -> None:
    data = wav_bytes(tmp_path)
    at = data.index(b"data")
    # An odd-sized chunk is padded to an even length.
    extra = b"LIST" + struct.pack("<I", 3) + b"abc\x00"
    path = tmp_path / "me.0.wav"
    path.write_bytes(left_open(data[:at] + extra + data[at:]))
    assert repair_header(path) is HeaderRepair.REPAIRED
    assert read_samples(path) == SAMPLES


def test_finishes_a_repair_stopped_between_its_two_writes(tmp_path: Path) -> None:
    data = wav_bytes(tmp_path)
    at = data.index(b"data")
    path = tmp_path / "me.0.wav"
    # RIFF size already written, data size still 0.
    path.write_bytes(data[: at + 4] + struct.pack("<I", 0) + data[at + 8 :])
    assert repair_header(path) is HeaderRepair.REPAIRED
    assert path.read_bytes() == data


def test_files_cut_inside_the_header_are_broken(tmp_path: Path) -> None:
    path = tmp_path / "me.0.wav"
    data = wav_bytes(tmp_path)
    for cut in (b"", b"RIFF\x00\x00", data[:20], b"not a wav file at all"):
        path.write_bytes(cut)
        assert repair_header(path) is HeaderRepair.BROKEN


def test_repair_audio_sets_broken_chunks_aside(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path, "m")
    audio = folder / "audio"
    audio.mkdir()
    (audio / "me.0.wav").write_bytes(left_open(wav_bytes(tmp_path)))
    (audio / "them.0.wav").write_bytes(wav_bytes(tmp_path))
    (audio / "them.300000.wav").write_bytes(b"RIFF\x00\x00")
    repo = LocalFolderRepository(tmp_path)
    log: list[str] = []

    done = repair_audio(repo, "m", log.append)

    assert done == {
        AudioChunk(Channel.ME, 0): HeaderRepair.REPAIRED,
        AudioChunk(Channel.THEM, 300000): HeaderRepair.BROKEN,
    }
    assert log == [
        "me.0.wav: repaired header of a file left open by a crash",
        "them.300000.wav: no readable audio (cut inside its header), set aside as .broken",
    ]
    stored = repo.load("m")
    assert stored.broken_audio == ("them.300000.wav.broken",)
    assert [c.channel for c in stored.audio] == [Channel.ME, Channel.THEM]
    assert repair_audio(repo, "m", log.append) == {}  # re-running changes nothing
