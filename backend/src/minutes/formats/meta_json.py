"""meta.json: `{"title", "startedAt", "language", "endedAt"?, "attendees"?}` written by the
Swift app. `attendees` lists who took part, the person recording first.

JSON-compatible, not byte-compatible: Swift's `JSONSerialization` writes
`"key" : value`, escapes `/` as `\\/` and orders keys arbitrarily, so we only
promise the same keys and values.

This reader is stricter than MeetingStore.swift, which falls back to "auto",
the folder name or no date when a field is missing or odd. The repository
adapter (#15) must catch the `ValueError` per meeting so one odd meta.json
cannot hide or crash the whole listing.
"""

import json
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from minutes.domain.meeting import Language, Meeting
from minutes.formats.timestamps import format_iso


class MetaFile(BaseModel):
    """Shape of the file on disk. Pydantic validates it at the boundary; the rest
    of the code only sees the `Meeting` dataclass.

    `Field(alias=...)` maps the camelCase JSON key to a snake_case attribute;
    `populate_by_name` lets Python code use either name."""

    model_config = ConfigDict(populate_by_name=True, strict=True)

    title: str
    started_at: Annotated[AwareDatetime, Field(alias="startedAt")]
    language: Language
    ended_at: Annotated[AwareDatetime | None, Field(alias="endedAt")] = None
    attendees: list[Annotated[str, Field(min_length=1)]] = []


def decode_meta(text: str) -> Meeting:
    meta = MetaFile.model_validate_json(text)
    return Meeting(meta.title, meta.started_at, meta.language, meta.ended_at, tuple(meta.attendees))


def encode_meta(meeting: Meeting) -> str:
    """Same keys and date shape as Swift; `endedAt` and `attendees` are omitted when
    unknown."""
    data: dict[str, str | list[str]] = {
        "title": meeting.title,
        "startedAt": format_iso(meeting.started_at),
        "language": meeting.language,
    }
    if meeting.ended_at is not None:
        data["endedAt"] = format_iso(meeting.ended_at)
    if meeting.attendees:
        data["attendees"] = list(meeting.attendees)
    return json.dumps(data, ensure_ascii=False, indent=2)
