"""`.chats/<id>.json`: a saved conversation (`domain/conversation.py`), which the backend
writes and the app reads. The page for people is docs/contracts.md, "Chat".

Until the backend kept the conversations, the app wrote these files, with the same keys
and none of `meeting_id`, `compacted` and `usage`. A key without a value is left out, as Swift does.
"""

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.chat import Digest, MeetingState, Moment
from minutes.domain.chunk import ChunkKind
from minutes.domain.conversation import (
    Compacted,
    Conversation,
    Exchange,
    SavedSource,
    Status,
    Usage,
)
from minutes.formats.timestamps import format_iso, parse_iso

SCHEMA_VERSION = 1

Milliseconds = Annotated[int, Field(ge=0)]


class _Model(BaseModel):
    # Unknown keys are errors: the next save would lose them.
    model_config = ConfigDict(extra="forbid")


class SourceJson(_Model):
    number: int
    meeting_id: str
    title: str
    state: MeetingState
    text: str
    kind: ChunkKind | None = None
    start_ms: Milliseconds | None = None


class ExchangeJson(_Model):
    id: str
    question: str
    asked_at: str
    status: Status
    steps: list[str]
    text: str
    outcome: str | None = None
    sources: list[SourceJson]
    error: str | None = None
    no_index: bool | None = None


class MomentJson(_Model):
    meeting_id: str
    start_ms: Milliseconds | None = None


class CompactedJson(_Model):
    through: str
    text: str
    sources: list[MomentJson]


class UsageJson(_Model):
    context_tokens: Annotated[int, Field(ge=0)]
    context_limit: Annotated[int, Field(ge=1)]
    spent_tokens: Annotated[int, Field(ge=0)]


class ConversationFile(_Model):
    schema_version: Literal[1]
    id: str
    exchanges: list[ExchangeJson]
    meeting_id: str | None = None
    compacted: CompactedJson | None = None
    usage: UsageJson | None = None


def decode_conversation(text: str) -> Conversation:
    """Raises ValueError."""
    file = ConversationFile.model_validate_json(text)
    compacted = None
    if file.compacted is not None:
        moments = tuple(Moment(s.meeting_id, s.start_ms) for s in file.compacted.sources)
        compacted = Compacted(file.compacted.through, Digest(file.compacted.text, moments))
    u = file.usage
    return Conversation(
        file.id,
        tuple(_exchange(e) for e in file.exchanges),
        file.meeting_id,
        compacted,
        u and Usage(u.context_tokens, u.context_limit, u.spent_tokens),
    )


def encode_conversation(conversation: Conversation) -> str:
    compacted, usage = conversation.compacted, conversation.usage
    data = {
        "schema_version": SCHEMA_VERSION,
        "id": conversation.id,
        "meeting_id": conversation.meeting_id,
        "exchanges": [
            {
                "id": e.id,
                "question": e.question,
                "asked_at": format_iso(e.asked_at),
                "status": e.status,
                "steps": list(e.steps),
                "text": e.text,
                "outcome": e.outcome,
                "sources": [
                    {
                        "number": s.number,
                        "meeting_id": s.meeting_id,
                        "title": s.title,
                        "state": s.state,
                        "kind": s.kind,
                        "start_ms": s.start_ms,
                        "text": s.text,
                    }
                    for s in e.sources
                ],
                "error": e.error,
                "no_index": e.no_index,
            }
            for e in conversation.exchanges
        ],
        "compacted": None
        if compacted is None
        else {
            "through": compacted.through,
            "text": compacted.digest.text,
            "sources": [
                {"meeting_id": s.meeting_id, "start_ms": s.start_ms}
                for s in compacted.digest.sources
            ],
        },
        "usage": None
        if usage is None
        else {
            "context_tokens": usage.context_tokens,
            "context_limit": usage.context_limit,
            "spent_tokens": usage.spent_tokens,
        },
    }
    return json.dumps(_without_nulls(data), ensure_ascii=False, indent=2) + "\n"


def _exchange(e: ExchangeJson) -> Exchange:
    return Exchange(
        id=e.id,
        question=e.question,
        asked_at=parse_iso(e.asked_at),
        status=e.status,
        steps=tuple(e.steps),
        text=e.text,
        outcome=e.outcome,
        sources=tuple(
            SavedSource(s.number, s.meeting_id, s.title, s.state, s.text, s.kind, s.start_ms)
            for s in e.sources
        ),
        error=e.error,
        no_index=e.no_index,
    )


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(v) for v in value]
    return value
