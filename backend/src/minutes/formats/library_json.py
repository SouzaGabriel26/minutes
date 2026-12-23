"""fixtures/library/library.json: the types of the library's meetings and the
questions about them (`domain/library.py`).

Strict and closed like the other JSON codecs. Keys that say nothing (an empty
list, no filter) are left out, so the file stays readable by hand.
"""

import json
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from minutes.domain.library import (
    Fact,
    Library,
    LibraryMeeting,
    MeetingFilter,
    Passage,
    PassageSource,
    Question,
    QuestionKind,
)
from minutes.formats.timestamps import format_hms, parse_hms

SCHEMA_VERSION = 1

Text = Annotated[str, Field(min_length=1)]
Slug = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]*$")]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class PassageJson(_Model):
    meeting: Slug
    source: PassageSource
    at: Annotated[str, Field(pattern=r"^[0-9]+:[0-5][0-9]:[0-5][0-9]$")]
    quote: Text


class FactJson(_Model):
    text: Text
    passages: Annotated[list[PassageJson], Field(min_length=1)]


class FilterJson(_Model):
    from_date: Annotated[date | None, Field(alias="from")] = None
    to_date: Annotated[date | None, Field(alias="to")] = None
    type: Text | None = None
    person: Text | None = None
    summarized: bool | None = None


class QuestionJson(_Model):
    id: Slug
    kind: QuestionKind
    language: Literal["pt", "en"]
    scope: Slug | None
    text: Text
    answer: Text
    facts: list[FactJson] = []
    meetings: list[Slug] = []
    filter: FilterJson | None = None


class MeetingJson(_Model):
    id: Slug
    type: Text


class LibraryFile(_Model):
    schema_version: Literal[1]
    asked_at: AwareDatetime
    meetings: Annotated[list[MeetingJson], Field(min_length=1)]
    questions: Annotated[list[QuestionJson], Field(min_length=1)]


def decode_library(text: str) -> Library:
    """Raises ValueError."""
    f = LibraryFile.model_validate_json(text)
    return Library(
        asked_at=f.asked_at,
        meetings=tuple(LibraryMeeting(m.id, m.type) for m in f.meetings),
        questions=tuple(
            Question(
                id=q.id,
                kind=q.kind,
                language=q.language,
                scope=q.scope,
                text=q.text,
                answer=q.answer,
                facts=tuple(Fact(x.text, tuple(map(_passage, x.passages))) for x in q.facts),
                meetings=tuple(q.meetings),
                filter=None if q.filter is None else _filter(q.filter),
            )
            for q in f.questions
        ),
    )


def encode_library(library: Library) -> str:
    """Stable key order and real UTF-8, like the other JSON files."""

    def question(q: Question) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": q.id,
            "kind": q.kind.value,
            "language": q.language,
            "scope": q.scope,
            "text": q.text,
            "answer": q.answer,
        }
        if q.facts:
            out["facts"] = [
                {
                    "text": f.text,
                    "passages": [
                        {
                            "meeting": p.meeting,
                            "source": p.source,
                            "at": format_hms(p.at_ms),
                            "quote": p.quote,
                        }
                        for p in f.passages
                    ],
                }
                for f in q.facts
            ]
        if q.meetings:
            out["meetings"] = list(q.meetings)
        if q.filter is not None:
            values = {
                "from": q.filter.from_date and q.filter.from_date.isoformat(),
                "to": q.filter.to_date and q.filter.to_date.isoformat(),
                "type": q.filter.type,
                "person": q.filter.person,
                "summarized": q.filter.summarized,
            }
            out["filter"] = {k: v for k, v in values.items() if v is not None}
        return out

    data = {
        "schema_version": SCHEMA_VERSION,
        "asked_at": library.asked_at.isoformat(),
        "meetings": [{"id": m.id, "type": m.type} for m in library.meetings],
        "questions": [question(q) for q in library.questions],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _passage(p: PassageJson) -> Passage:
    return Passage(p.meeting, p.source, parse_hms(p.at), p.quote)


def _filter(f: FilterJson) -> MeetingFilter:
    return MeetingFilter(f.from_date, f.to_date, f.type, f.person, f.summarized)
