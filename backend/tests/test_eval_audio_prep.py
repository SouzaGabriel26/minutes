"""Comparing the port's prepared audio with the scripts', on hand-made folders."""

from array import array
from pathlib import Path

from minutes.audio_prep.wav import write_samples
from minutes.evals.audio_prep import ChunkComparison, compare_folders


def folder(root: Path, files: dict[str, list[int]]) -> Path:
    for name, samples in files.items():
        path = root / "audio" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        write_samples(path, array("h", samples))
    return root


def test_same_decisions_and_audio_within_one_step_match(tmp_path: Path) -> None:
    script = folder(
        tmp_path / "a", {"me.0.wav": [1, 2], "original/me.0.wav": [5, 5], "them.0.wav": [3]}
    )
    port = folder(
        tmp_path / "b", {"me.0.wav": [1, 3], "original/me.0.wav": [5, 5], "them.0.wav": [3]}
    )
    assert compare_folders(script, port) == [
        ChunkComparison("me.0.wav", True, True, 1),
        ChunkComparison("them.0.wav", False, False, 0),
    ]
    assert all(row.matches for row in compare_folders(script, port))


def test_a_different_decision_or_audio_or_file_set_does_not_match(tmp_path: Path) -> None:
    script = folder(tmp_path / "a", {"me.0.wav": [1, 2], "original/me.0.wav": [5, 5]})
    port = folder(tmp_path / "b", {"me.0.wav": [5, 5], "me.5000.wav": [0]})
    (port / "audio" / "them.0.wav.broken").write_bytes(b"RIFF")
    rows = {row.name: row for row in compare_folders(script, port)}
    assert rows["me.0.wav"] == ChunkComparison("me.0.wav", True, False, 4)
    assert rows["me.5000.wav"] == ChunkComparison("me.5000.wav", None, False, None)
    assert rows["them.0.wav.broken"].script_removed is None
    assert not any(row.matches for row in rows.values())
