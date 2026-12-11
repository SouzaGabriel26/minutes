"""Transcription: the door the evals use to turn a meeting folder's audio into
transcript.md. Today's adapter runs `scripts/transcribe.sh`
(`adapters/transcribe_script.py`); the Phase 1 port plugs in here too, so the
same eval measures both.
"""

from pathlib import Path
from typing import Protocol


class TranscriptionError(RuntimeError):
    """The pipeline is missing or failed on a meeting."""


class Transcriber(Protocol):
    def transcribe(self, folder: Path, language: str) -> None:
        """Writes `folder/transcript.md` from `folder/audio/`, keeping the audio.
        `language` is meta.json's value (`auto`, `pt`, `en`). Raises
        `TranscriptionError`."""
        ...
