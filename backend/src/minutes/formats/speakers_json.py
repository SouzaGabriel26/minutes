"""speakers.json: the names laid over the transcript's labels (`domain/speakers.py`).

    {"schema_version": 1,
     "speakers": [{"label": "Them (Speaker 2)", "name": "Marcus Webb",
                   "source": "inferred", "score": 0.95, "shown": true}]}

Written by `minutes summarize` and by the app when the user names someone; the
app shows `name` where `shown` is true and offers the others for the user to confirm.
"""

import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.speakers import SpeakerName

SCHEMA_VERSION = 1

Text = Annotated[str, Field(min_length=1)]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class SpeakerNameJson(_Model):
    label: Text
    name: Text
    source: Literal["attendee", "inferred", "user"]
    score: Annotated[float, Field(ge=0, le=1)]
    shown: bool


class SpeakersFile(_Model):
    schema_version: Literal[1]
    speakers: list[SpeakerNameJson]


def decode_speaker_names(text: str) -> tuple[SpeakerName, ...]:
    """Raises ValueError."""
    model = SpeakersFile.model_validate_json(text)
    labels = [p.label for p in model.speakers]
    if len(set(labels)) != len(labels):
        raise ValueError("a label is named twice")
    return tuple(SpeakerName(p.label, p.name, p.source, p.score, p.shown) for p in model.speakers)


def encode_speaker_names(names: tuple[SpeakerName, ...]) -> str:
    data = {
        "schema_version": SCHEMA_VERSION,
        "speakers": [
            {
                "label": n.label,
                "name": n.name,
                "source": n.source,
                "score": n.score,
                "shown": n.shown,
            }
            for n in names
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
