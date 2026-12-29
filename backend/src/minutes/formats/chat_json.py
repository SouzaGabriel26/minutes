"""What the app and `minutes serve` say to each other: a question as a JSON object, and
its answer as one JSON object per line. The page for people is docs/contracts.md."""

import json
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.chat import Answer, ChatEvent, Question, Source, Spent, Step, TextPiece
from minutes.formats.timestamps import format_iso

MAX_QUESTION_CHARS = 10_000

# A UUID: it names the conversation's file.
Id = Annotated[str, Field(pattern=r"^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$")]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AskJson(_Model):
    conversation_id: Id
    exchange_id: Id
    question: Annotated[str, Field(min_length=1, max_length=MAX_QUESTION_CHARS)]
    meeting_id: str | None = None
    replaces: list[Id] = []

    def to_question(self) -> Question:
        return Question(
            self.conversation_id,
            self.exchange_id,
            self.question,
            self.meeting_id,
            frozenset(self.replaces),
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
        case TextPiece():
            return _line({"type": "text", "text": event.text})
        case Spent():
            raise ValueError("what a call spent is saved, not sent")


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
