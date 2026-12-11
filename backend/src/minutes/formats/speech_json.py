"""The JSON the `speech` tool prints (`speech diarize --json`, `speech embed-speaker
--json`), after the progress lines it prints first."""

from pydantic import BaseModel, ConfigDict

from minutes.domain.voices import LocalTurn

_STRICT = ConfigDict(strict=True)


class _Segment(BaseModel):
    model_config = _STRICT  # other keys are ignored

    start: float
    end: float
    speaker: int | str


class _Diarization(BaseModel):
    model_config = _STRICT

    segments: list[_Segment]


class _Embedding(BaseModel):
    model_config = _STRICT

    embedding: list[float]


def json_part(output: str) -> str:
    """The JSON object after any progress lines. Raises ValueError when there is none."""
    if output.startswith("{"):
        return output
    start = output.find("\n{") + 1
    if start == 0:
        raise ValueError("no JSON in speech output")
    return output[start:]


def decode_diarization(output: str) -> list[LocalTurn]:
    segments = _Diarization.model_validate_json(json_part(output)).segments
    return [LocalTurn(s.start, s.end, s.speaker) for s in segments]


def decode_embedding(output: str) -> list[float]:
    return _Embedding.model_validate_json(json_part(output)).embedding
