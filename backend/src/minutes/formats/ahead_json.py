"""audio/ahead.json, what `minutes transcribe-ahead` finished during the recording:

    {"schema_version": 1, "model": "ggml-large-v3-turbo-q5_0.bin",
     "files": {"me.0": {"clips": [[ms, ms]], "echo_delay": samples | null}}}

A file is listed once its Whisper output is saved next to it. `minutes transcribe` reuses
those and deletes this one, so Transcribe Again starts from the audio."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict

from minutes.domain.ahead import HeardAhead, HeardFile
from minutes.formats.audio_names import chunk_stem, parse_chunk_filename

_STRICT = ConfigDict(strict=True, extra="forbid")


class _File(BaseModel):
    model_config = _STRICT

    clips: list[list[int]]
    echo_delay: int | None


class _Ahead(BaseModel):
    model_config = _STRICT

    schema_version: Literal[1]
    model: str
    files: dict[str, _File]


def decode_ahead(text: str) -> HeardAhead:
    data = _Ahead.model_validate_json(text)
    files = {}
    for stem, file in data.files.items():
        if any(len(clip) != 2 for clip in file.clips):
            raise ValueError(f"{stem}: a clip is a start and an end")
        clips = tuple((start, end) for start, end in file.clips)
        files[parse_chunk_filename(f"{stem}.wav")] = HeardFile(clips, file.echo_delay)
    return HeardAhead(data.model, files)


def encode_ahead(ahead: HeardAhead) -> str:
    files = {
        chunk_stem(chunk): {"clips": [list(c) for c in f.clips], "echo_delay": f.echo_delay}
        for chunk, f in ahead.files.items()
    }
    return json.dumps({"schema_version": 1, "model": ahead.model, "files": files})
