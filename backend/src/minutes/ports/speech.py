"""Text to speech: the door the fixture renderer (#12) uses to turn a script's
turns into audio. Today's adapter is macOS `say` (`adapters/macos_say.py`).

Audio crosses this port as 16 kHz mono 16-bit samples, the format the app
records, so the renderer never resamples.
"""

from array import array
from dataclasses import dataclass
from typing import Protocol

SAMPLE_RATE = 16_000


@dataclass(frozen=True, slots=True)
class Voice:
    name: str  # what the engine is asked for, e.g. "Luciana"
    locale: str  # e.g. "pt_BR", "en_US"


class SpeechError(RuntimeError):
    """The engine is missing or failed to speak."""


class SpeechSynthesizer(Protocol):
    def voices(self) -> list[Voice]:
        """Every installed voice. Raises `SpeechError` when the engine is missing."""
        ...

    def synthesize(self, text: str, voice: Voice) -> array:
        """`text` spoken by `voice`, as int16 samples (`array("h")`) at SAMPLE_RATE,
        mono. Raises `SpeechError`."""
        ...
