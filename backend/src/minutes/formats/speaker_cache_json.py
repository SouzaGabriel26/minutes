"""audio/speakers/them.<offset-ms>.json, diarize.py's per-chunk cache:

    {"turns": [{"start": s, "end": s, "speaker": n}], "embeddings": {"n": [..]},
     "seconds": {"n": s}}

Times are float seconds from the chunk's start. The embeddings are voiceprints,
which is why the audio cleanup deletes these files along with the audio."""

import json

from pydantic import BaseModel, ConfigDict

from minutes.domain.voices import ChunkVoices, LocalTurn

_STRICT = ConfigDict(strict=True)


class _Turn(BaseModel):
    # The diarizer's segments carry more keys than these; they are not needed.
    model_config = _STRICT

    start: float
    end: float
    speaker: int | str


class _Cache(BaseModel):
    model_config = _STRICT

    turns: list[_Turn]
    embeddings: dict[str, list[float]]
    seconds: dict[str, float]


def decode_speaker_cache(text: str) -> ChunkVoices:
    cache = _Cache.model_validate_json(text)
    return ChunkVoices(
        tuple(LocalTurn(t.start, t.end, t.speaker) for t in cache.turns),
        {k: tuple(v) for k, v in cache.embeddings.items()},
        dict(cache.seconds),
    )


def encode_speaker_cache(voices: ChunkVoices) -> str:
    """Compact `json.dumps` output, in diarize.py's key order."""
    return json.dumps(
        {
            "turns": [
                {"start": t.start_s, "end": t.end_s, "speaker": t.speaker} for t in voices.turns
            ],
            "embeddings": {k: list(v) for k, v in voices.embeddings.items()},
            "seconds": voices.seconds,
        }
    )
