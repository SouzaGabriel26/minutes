"""Compares the ported audio preparation with `scripts/repair_wav.py` + `scripts/aec.py`
on copies of the same meeting (#16).

The port must take the same decision for every mic chunk (echo removed or kept)
and write the same audio. Both sides run the same speexdsp on the same input
with the same arithmetic, so the audio is expected to be identical; the
tolerance only absorbs a one-step rounding difference per sample."""

import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

from minutes.audio_prep.wav import read_samples

# Largest per-sample difference, in 16-bit steps, still counted as the same audio.
MAX_SAMPLE_DIFF = 1


@dataclass(frozen=True, slots=True)
class ChunkComparison:
    name: str  # me.<offset>.wav, or a file only one side has
    script_removed: bool | None  # None: the file is missing on that side
    port_removed: bool | None
    max_diff: int | None  # None when either side has no readable audio

    @property
    def matches(self) -> bool:
        return (
            self.script_removed is not None
            and self.script_removed == self.port_removed
            and self.max_diff is not None
            and self.max_diff <= MAX_SAMPLE_DIFF
        )


def compare_folders(script: Path, port: Path) -> list[ChunkComparison]:
    """One row per file under audio/ on either side (originals folded into their
    chunk's row): a chunk counts as cleaned when audio/original/ holds its recording."""
    names = sorted(_audio_files(script) | _audio_files(port))
    rows = []
    for name in names:
        a, b = script / "audio" / name, port / "audio" / name
        rows.append(
            ChunkComparison(
                name,
                _removed(script, name),
                _removed(port, name),
                _max_diff(a, b) if name.endswith(".wav") else _same_bytes(a, b),
            )
        )
    return rows


def _audio_files(folder: Path) -> set[str]:
    audio = folder / "audio"
    return {p.name for p in audio.iterdir() if p.is_file()} if audio.is_dir() else set()


def _removed(folder: Path, name: str) -> bool | None:
    if not (folder / "audio" / name).exists():
        return None
    return (folder / "audio" / "original" / name).exists()


def _max_diff(a: Path, b: Path) -> int | None:
    try:
        x, y = read_samples(a), read_samples(b)
    except (OSError, EOFError, ValueError, wave.Error):
        return None
    if len(x) != len(y):
        return None
    return _largest_gap(x, y)


def _largest_gap(x: array, y: array) -> int:
    return max((abs(p - q) for p, q in zip(x, y, strict=True)), default=0)


def _same_bytes(a: Path, b: Path) -> int | None:
    """For a file that isn't audio (a set-aside .wav.broken): 0 when identical."""
    try:
        return 0 if a.read_bytes() == b.read_bytes() else None
    except OSError:
        return None
