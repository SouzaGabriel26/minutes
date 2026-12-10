"""Audio capture types: which side of the call a recording came from."""

from dataclasses import dataclass
from enum import StrEnum


class Channel(StrEnum):
    """Values are the prefixes used in audio file names (`me.5000.wav`)."""

    ME = "me"  # microphone: the user
    THEM = "them"  # system audio: everybody else


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """One audio segment. The app starts a new one on every device or sample-rate
    change and every ~5 minutes, so a meeting has many per channel."""

    channel: Channel
    offset_ms: int  # milliseconds from the meeting start to the first sample

    def __post_init__(self) -> None:
        if self.offset_ms < 0:
            raise ValueError(f"offset_ms must be >= 0, got {self.offset_ms}")
