"""Speech to text for a meeting's audio chunks: the port of `scripts/transcribe.py`
(#17). The only adapter is whisper.cpp (`adapters/whisper_cpp.py`); tests use fakes.

Not to be confused with `ports/transcriber.py`, the folder-level door the evals
use to run a whole pipeline (audio in, transcript.md out)."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from minutes.domain.audio import AudioChunk
from minutes.domain.transcript import ChunkTranscript

Log = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class ChunkAudio:
    chunk: AudioChunk
    path: Path  # a local WAV file whisper.cpp can open


@dataclass(frozen=True, slots=True)
class TranscribedChunk:
    chunk: AudioChunk
    transcript: ChunkTranscript  # segments already on the meeting timeline
    speech_clips: int  # stretches of speech sent to the recognizer, for the log line


class ChunkTranscriber(Protocol):
    def transcribe(
        self, audio: Sequence[ChunkAudio], language: str, log: Log
    ) -> list[TranscribedChunk]:
        """One result per chunk, in the order given. `language` is meta.json's value
        (`auto`, `pt`, `en`); with `auto` it is detected once per channel. `STATUS`
        lines go to `log`. Raises `TranscriptionError`."""
        ...
