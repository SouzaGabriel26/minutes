"""type.json: what kind of meeting it was (`domain/meeting_type.py`).

{"schema_version": 1, "name": "planning", "source": "llm"}

`TypeDraft` is what the LLM is asked for.
"""

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.meeting_type import MeetingType

SCHEMA_VERSION = 1

Text = Annotated[str, Field(min_length=1)]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class TypeDraft(_Model):
    type: Annotated[Text, Field(description="The meeting's type, one to three words.")]


class TypeFile(_Model):
    schema_version: Literal[1]
    name: Text
    source: Literal["llm", "user"]


def type_json_schema() -> dict[str, Any]:
    return TypeDraft.model_json_schema()


def decode_type_draft(text: str) -> str:
    """Raises ValueError."""
    return TypeDraft.model_validate_json(text).type


def decode_type(text: str) -> MeetingType:
    """Raises ValueError."""
    model = TypeFile.model_validate_json(text)
    return MeetingType(model.name, model.source)


def encode_type(type: MeetingType) -> str:
    data = {"schema_version": SCHEMA_VERSION, "name": type.name, "source": type.source}
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
