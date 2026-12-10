"""audio/speakers/turns.json: `[{"start": ms, "end": ms, "speaker": n | null}]`."""

import json

from pydantic import BaseModel, ConfigDict, RootModel

from minutes.domain.transcript import VoiceTurn


class _Entry(BaseModel):
    model_config = ConfigDict(strict=True)  # "5" or true are errors, not coerced

    start: int
    end: int
    speaker: int | None


class TurnsFile(RootModel[list[_Entry]]):
    """A RootModel validates a top-level JSON array rather than an object."""


def decode_turns(text: str) -> list[VoiceTurn]:
    return [VoiceTurn(e.start, e.end, e.speaker) for e in TurnsFile.model_validate_json(text).root]


def encode_turns(turns: list[VoiceTurn]) -> str:
    """Compact `json.dumps` output, as diarize.py writes it."""
    return json.dumps([{"start": t.start_ms, "end": t.end_ms, "speaker": t.voice} for t in turns])
