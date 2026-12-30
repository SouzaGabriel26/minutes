"""What was done with a meeting's audio before anybody asked for its transcript:
`minutes transcribe-ahead`, run during the recording, leaves it for `minutes transcribe`."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from minutes.domain.audio import AudioChunk


@dataclass(frozen=True, slots=True)
class HeardFile:
    """One audio file whose Whisper output is saved. `clips` are the stretches of speech
    Whisper heard, in ms from the file's start: the language is chosen from the clips of
    every file, so the job needs them without looking for speech again. `echo_delay` is
    for the mic only: the speaker-to-mic delay (in samples) known after this file, which
    a later file too short to measure one reuses; None when none was measured yet."""

    clips: tuple[tuple[int, int], ...]
    echo_delay: int | None = None


@dataclass(frozen=True, slots=True)
class HeardAhead:
    """`model` is the Whisper model that heard the files: one transcript never mixes two."""

    model: str
    files: Mapping[AudioChunk, HeardFile] = field(default_factory=dict)
