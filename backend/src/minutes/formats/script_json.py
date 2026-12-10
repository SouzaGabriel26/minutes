"""fixtures/meetings/<id>/script.json: a synthetic meeting's script and ground truth.

Two shapes share their parts:
- `ScriptDraft` is what the LLM is asked to return (its JSON Schema goes into the
  request). It leaves out what the case already fixes (id, kind, language, date)
  and the turn times, which only exist once the audio is rendered (#12).
- `ScriptFile` is the file on disk: the draft plus those fields and a
  `schema_version`.

Both are strict (no "5" -> 5 coercion) and forbid unknown keys, so a misspelled
field fails loudly instead of being dropped.
"""

import json
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.script import (
    ActionItem,
    Decision,
    MeetingKind,
    MeetingScript,
    Participant,
    ScriptLanguage,
    ScriptNote,
    ScriptTurn,
)

SCHEMA_VERSION = 1

Text = Annotated[str, Field(min_length=1)]
Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
TurnId = Annotated[str, Field(pattern=r"^t[0-9]+$")]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class ParticipantJson(_Model):
    id: Annotated[Slug, Field(description="Short lowercase id used by turns and items.")]
    name: Text
    role: Annotated[Text, Field(description="Job or role in this meeting.")]


class DraftTurnJson(_Model):
    id: Annotated[TurnId, Field(description='"t1", "t2", ... in speaking order.')]
    speaker: Annotated[Slug, Field(description="Participant id.")]
    text: Annotated[Text, Field(description="Exactly what is said, as spoken words.")]
    overlaps_previous: Annotated[
        bool, Field(description="True when this turn starts before the previous one ends.")
    ] = False


class TurnJson(DraftTurnJson):
    start_ms: int | None = None
    end_ms: int | None = None


class NoteJson(_Model):
    after_turn: Annotated[TurnId, Field(description="Turn id the note is typed after.")]
    text: Text


class DecisionJson(_Model):
    text: Annotated[Text, Field(description="The decision in one sentence.")]
    turn: Annotated[TurnId, Field(description="Id of the turn where it is stated.")]
    quote: Annotated[Text, Field(description="Verbatim excerpt of that turn's text.")]


class ActionItemJson(_Model):
    owner: Annotated[Slug, Field(description="Participant id of who will do it.")]
    task: Text
    due: Annotated[
        date | None, Field(description="Absolute deadline (YYYY-MM-DD), or null if none is set.")
    ]
    turn: Annotated[TurnId, Field(description="Id of the turn where it is assigned.")]
    quote: Annotated[Text, Field(description="Verbatim excerpt of that turn's text.")]


class ScriptDraft(_Model):
    title: Text
    topic: Text
    you: Annotated[Slug, Field(description="Participant id of the person recording.")]
    participants: Annotated[list[ParticipantJson], Field(min_length=2)]
    turns: Annotated[list[DraftTurnJson], Field(min_length=1)]
    notes: list[NoteJson]
    decisions: list[DecisionJson]
    action_items: list[ActionItemJson]


class ScriptFile(ScriptDraft):
    schema_version: Literal[1]
    id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]*$")]
    kind: MeetingKind
    language: ScriptLanguage
    date: date
    turns: Annotated[list[TurnJson], Field(min_length=1)]  # type: ignore[assignment]


def draft_json_schema() -> dict[str, Any]:
    """The JSON Schema an LLM must follow to write a draft."""
    return ScriptDraft.model_json_schema()


def decode_draft(
    text: str, *, id: str, kind: MeetingKind, language: ScriptLanguage, on: date
) -> MeetingScript:
    """An LLM answer plus the fields its case fixes. Raises ValueError."""
    d = ScriptDraft.model_validate_json(text)
    return MeetingScript(
        id=id,
        kind=kind,
        language=language,
        title=d.title,
        date=on,
        topic=d.topic,
        you=d.you,
        participants=tuple(Participant(p.id, p.name, p.role) for p in d.participants),
        turns=tuple(ScriptTurn(t.id, t.speaker, t.text, t.overlaps_previous) for t in d.turns),
        notes=_notes(d.notes),
        decisions=_decisions(d.decisions),
        action_items=_action_items(d.action_items),
    )


def decode_script(text: str) -> MeetingScript:
    f = ScriptFile.model_validate_json(text)
    return MeetingScript(
        id=f.id,
        kind=f.kind,
        language=f.language,
        title=f.title,
        date=f.date,
        topic=f.topic,
        you=f.you,
        participants=tuple(Participant(p.id, p.name, p.role) for p in f.participants),
        turns=tuple(
            ScriptTurn(t.id, t.speaker, t.text, t.overlaps_previous, t.start_ms, t.end_ms)
            for t in f.turns
        ),
        notes=_notes(f.notes),
        decisions=_decisions(f.decisions),
        action_items=_action_items(f.action_items),
    )


def encode_script(s: MeetingScript) -> str:
    """Stable key order and real UTF-8 (not \\u escapes), so diffs of the
    committed fixtures stay readable. Turn times are written only once known."""

    def turn(t: ScriptTurn) -> dict[str, Any]:
        out: dict[str, Any] = {"id": t.id, "speaker": t.speaker, "text": t.text}
        if t.overlaps_previous:
            out["overlaps_previous"] = True
        if t.start_ms is not None:
            out["start_ms"] = t.start_ms
            out["end_ms"] = t.end_ms
        return out

    data = {
        "schema_version": SCHEMA_VERSION,
        "id": s.id,
        "kind": s.kind.value,
        "language": s.language,
        "title": s.title,
        "date": s.date.isoformat(),
        "topic": s.topic,
        "you": s.you,
        "participants": [{"id": p.id, "name": p.name, "role": p.role} for p in s.participants],
        "turns": [turn(t) for t in s.turns],
        "notes": [{"after_turn": n.after_turn, "text": n.text} for n in s.notes],
        "decisions": [{"text": d.text, "turn": d.turn, "quote": d.quote} for d in s.decisions],
        "action_items": [
            {
                "owner": a.owner,
                "task": a.task,
                "due": a.due.isoformat() if a.due else None,
                "turn": a.turn,
                "quote": a.quote,
            }
            for a in s.action_items
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _notes(notes: list[NoteJson]) -> tuple[ScriptNote, ...]:
    return tuple(ScriptNote(n.after_turn, n.text) for n in notes)


def _decisions(decisions: list[DecisionJson]) -> tuple[Decision, ...]:
    return tuple(Decision(d.text, d.turn, d.quote) for d in decisions)


def _action_items(items: list[ActionItemJson]) -> tuple[ActionItem, ...]:
    return tuple(ActionItem(a.owner, a.task, a.due, a.turn, a.quote) for a in items)
