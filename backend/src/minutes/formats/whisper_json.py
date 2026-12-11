"""Per-chunk Whisper output as transcribe.py writes it (`audio/<stem>.json`)."""

import json

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.audio import AudioChunk
from minutes.domain.transcript import ChunkTranscript, Segment

# strict=True: no silent coercion ("5" -> 5, true -> 1); a wrong type is an error.
_STRICT = ConfigDict(strict=True, populate_by_name=True)


class _Offsets(BaseModel):
    """`from` is a Python keyword, so the attribute is `from_ms` with an alias."""

    model_config = _STRICT

    from_ms: int = Field(alias="from")
    to_ms: int = Field(alias="to")


class _Item(BaseModel):
    model_config = _STRICT

    offsets: _Offsets
    text: str


class WhisperFile(BaseModel):
    # whisper.cpp adds many other keys; pydantic ignores unknown ones by default.
    model_config = _STRICT

    language: str
    transcription: list[_Item] = []


def decode_whisper(text: str, chunk: AudioChunk) -> ChunkTranscript:
    """Offsets in the file are relative to the chunk, so shift them onto the
    meeting timeline. Text is kept as-is: filtering is pipeline logic."""
    file = WhisperFile.model_validate_json(text)
    return ChunkTranscript(
        file.language,
        tuple(
            Segment(
                chunk.channel,
                chunk.offset_ms + item.offsets.from_ms,
                chunk.offset_ms + item.offsets.to_ms,
                item.text,
            )
            for item in file.transcription
        ),
    )


def encode_whisper(transcript: ChunkTranscript, chunk: AudioChunk) -> str:
    """Inverse of `decode_whisper`, formatted like transcribe.py's `write_segments`."""
    for s in transcript.segments:
        if s.channel != chunk.channel or s.start_ms < chunk.offset_ms:
            raise ValueError(f"segment {s} does not belong to chunk {chunk}")
    data = {
        "language": transcript.language,
        "transcription": [
            {
                "offsets": {
                    "from": s.start_ms - chunk.offset_ms,
                    "to": s.end_ms - chunk.offset_ms,
                },
                "text": s.text,
            }
            for s in transcript.segments
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=1)


class _CliOutput(BaseModel):
    # whisper-cli's own `-oj` file: `transcription` beside systeminfo, model,
    # params and result, which are ignored. A file with no speech has no items.
    model_config = _STRICT

    transcription: list[_Item] = []


def decode_whisper_cli(text: str) -> list[tuple[int, int, str]]:
    """whisper-cli's `<clip>.wav.json` -> [(from_ms, to_ms, text)], offsets relative
    to the clip it transcribed."""
    output = _CliOutput.model_validate_json(text)
    return [(i.offsets.from_ms, i.offsets.to_ms, i.text) for i in output.transcription]
