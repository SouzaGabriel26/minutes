"""audio/speakers/them.<offset-ms>.json, diarize.py's per-chunk cache:

    {"turns": [{"start": s, "end": s, "speaker": n}], "embeddings": {"n": [..]},
     "seconds": {"n": s},
     "lines": [{"start": ms, "end": ms, "embedding": [..]}]}

`lines` is there once the voice check has run (`voices/check.py`). Other times are
float seconds from the chunk's start. The embeddings are voiceprints, which is why
the audio cleanup deletes these files along with the audio."""

import json

from pydantic import BaseModel, ConfigDict

from minutes.domain.voices import ChunkVoices, LineVoice, LocalTurn

_STRICT = ConfigDict(strict=True)


class _Turn(BaseModel):
    # The diarizer's segments carry more keys than these; they are not needed.
    model_config = _STRICT

    start: float
    end: float
    speaker: int | str


class _Line(BaseModel):
    model_config = _STRICT

    start: int
    end: int
    embedding: list[float]


class _Cache(BaseModel):
    model_config = _STRICT

    turns: list[_Turn]
    embeddings: dict[str, list[float]]
    seconds: dict[str, float]
    lines: list[_Line] = []


def decode_speaker_cache(text: str) -> ChunkVoices:
    cache = _Cache.model_validate_json(text)
    return ChunkVoices(
        tuple(LocalTurn(t.start, t.end, t.speaker) for t in cache.turns),
        {k: tuple(v) for k, v in cache.embeddings.items()},
        dict(cache.seconds),
        tuple(LineVoice(x.start, x.end, tuple(x.embedding)) for x in cache.lines),
    )


def encode_speaker_cache(voices: ChunkVoices) -> str:
    """Compact `json.dumps` output, in diarize.py's key order."""
    data: dict[str, object] = {
        "turns": [{"start": t.start_s, "end": t.end_s, "speaker": t.speaker} for t in voices.turns],
        "embeddings": {k: list(v) for k, v in voices.embeddings.items()},
        "seconds": voices.seconds,
    }
    if voices.lines:
        data["lines"] = [
            {"start": x.start_ms, "end": x.end_ms, "embedding": list(x.embedding)}
            for x in voices.lines
        ]
    return json.dumps(data)
