"""Converting the first app version's `.caf` recordings into the WAV chunks the
pipeline reads. The only adapter is ffmpeg (`adapters/ffmpeg.py`)."""

from pathlib import Path
from typing import Protocol


class AudioConverter(Protocol):
    def check_installed(self) -> None:
        """Raises `TranscriptionError` when the converter is missing."""
        ...

    def to_wav(self, source: Path, target: Path) -> None:
        """Writes `source` to `target` as 16 kHz mono 16-bit WAV, whatever `target`'s
        name. Raises `TranscriptionError`."""
        ...
