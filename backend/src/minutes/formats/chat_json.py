"""What the app and `minutes serve` say to each other: a question as a JSON object, and
its answer as one JSON object per line. The page for people is docs/contracts.md."""

import json
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.chat import Answer, Ask, ChatEvent, ChatTurn, Moment, Role, Source, Step
from minutes.formats.timestamps import format_iso

MAX_QUESTION_CHARS = 10_000


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MomentJson(_Model):
    meeting_id: str
    start_ms: Annotated[int | None, Field(ge=0)] = None


class TurnJson(_Model):
    role: Role
    text: str
    sources: list[MomentJson] = []


class AskJson(_Model):
    question: Annotated[str, Field(min_length=1, max_length=MAX_QUESTION_CHARS)]
    meeting_id: str | None = None
    history: list[TurnJson] = []

    def ask(self) -> Ask:
        return Ask(
            self.question,
            self.meeting_id,
            tuple(
                ChatTurn(t.role, t.text, tuple(Moment(s.meeting_id, s.start_ms) for s in t.sources))
                for t in self.history
            ),
        )


def encode_event(event: ChatEvent) -> str:
    match event:
        case Step():
            return _line({"type": "step", "tool": event.tool, "label": event.label})
        case Answer():
            return _line(
                {
                    "type": "answer",
                    "outcome": event.outcome,
                    "text": event.text,
                    "sources": [_source(s) for s in event.sources],
                }
            )
        case _:
            return _line({"type": "text", "text": event.text})


def encode_error(message: str, no_index: bool = False) -> str:
    return _line({"type": "error", "message": message, "no_index": no_index})


def _source(source: Source) -> dict[str, Any]:
    return {
        "number": source.number,
        "meeting_id": source.meeting_id,
        "title": source.title,
        "started_at": format_iso(source.started_at),
        "state": source.state,
        "kind": source.kind,
        "start_ms": source.start_ms,
        "end_ms": source.end_ms,
        "text": source.text,
    }


def _line(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False) + "\n"
