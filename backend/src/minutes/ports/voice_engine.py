"""Speaker diarization and voice embeddings for the "them" channel: the engine
behind voice separation (#18). The only adapter runs the `speech` tool
(`adapters/speech_cli.py`); tests use fakes."""

from pathlib import Path
from typing import Protocol

from minutes.domain.voices import LocalTurn


class VoiceEngineUnavailableError(RuntimeError):
    """The engine can't run at all (no network, stalled): trying the next file is pointless."""


class VoiceEngine(Protocol):
    def available(self) -> bool:
        """False when the engine is not installed: voice separation is skipped."""
        ...

    def diarize(self, wav: Path, max_speakers: int | None = None) -> list[LocalTurn]:
        """Who spoke when in one WAV file, with at most `max_speakers` people when the
        meeting's attendees are known. Raises `VoiceEngineUnavailableError`, or
        `ValueError` when only this file failed."""
        ...

    def embed(self, wav: Path) -> list[float]:
        """A voice embedding of the one speaker in `wav` (not normalized). Raises
        like `diarize`."""
        ...
