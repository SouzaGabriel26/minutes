"""Voice separation types: who spoke when inside one "them" audio chunk, before
the chunks' voices are linked into the meeting's `VoiceTurn`s."""

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class LocalTurn:
    """A stretch of one chunk where the diarizer heard one speaker. Times are float
    seconds from the chunk's start, as the diarizer reports them; `speaker` is its
    label for the voice, meaningful only within that chunk."""

    start_s: float
    end_s: float
    speaker: int | str

    @property
    def key(self) -> str:
        """The label as the per-chunk dicts key it (JSON object keys are strings)."""
        return str(self.speaker)


@dataclass(frozen=True, slots=True)
class LineVoice:
    """The voice embedding (unit length) of one Whisper line, in ms from the chunk's
    start: what the voice check compares with each person's voice. The embedding is empty
    when the engine could not make one."""

    start_ms: int
    end_ms: int
    embedding: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class ChunkVoices:
    """Everything voice separation learned about one chunk: the content of its cache,
    `audio/speakers/them.<offset-ms>.json`.

    `seconds` has every local speaker, in order of first appearance, with how long
    it spoke. `embeddings` has a unit-length voice embedding for those that spoke
    long enough to get one. `lines` holds the voice check's embeddings, empty until it
    has run on the chunk. The dicts are never mutated after construction."""

    turns: tuple[LocalTurn, ...]
    embeddings: dict[str, tuple[float, ...]] = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)
    lines: tuple[LineVoice, ...] = ()
