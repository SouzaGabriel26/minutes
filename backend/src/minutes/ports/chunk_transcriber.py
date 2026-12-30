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
class TranscribedChunk:
    chunk: AudioChunk
    transcript: ChunkTranscript  # segments already on the meeting timeline
    clips: tuple[tuple[int, int], ...]  # speech sent to the recognizer, in ms of the chunk

    @property
    def speech_clips(self) -> int:
        return len(self.clips)


@dataclass(frozen=True, slots=True)
class ChunkAudio:
    """`heard` is what an earlier run made of the file: with `auto`, its clips count for
    the language like any other's, and it is transcribed again only if its channel turns
    out to be in another one. `settled` files are never transcribed again, whatever the
    language: they are there for their clips."""

    chunk: AudioChunk
    path: Path  # a local WAV file whisper.cpp can open
    heard: TranscribedChunk | None = None
    settled: bool = False


class ChunkTranscriber(Protocol):
    @property
    def model(self) -> str:
        """Names what does the work: the output of two models is never mixed."""
        ...

    def transcribe(
        self, audio: Sequence[ChunkAudio], language: str, log: Log
    ) -> list[TranscribedChunk]:
        """One result per chunk, in the order given. `language` is meta.json's value
        (`auto`, `pt`, `en`); with `auto` it is detected once per channel. `STATUS`
        lines go to `log`. Raises `TranscriptionError`."""
        ...
