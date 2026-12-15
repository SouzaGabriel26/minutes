"""summary.json: the structured summary that summary.md is rendered from.

Two shapes share their parts, as in script_json:
- `SummaryDraft` is what the LLM is asked to return (its JSON Schema goes into the
  `claude -p --json-schema` request).
- `SummaryFile` is the file in the meeting folder: the draft plus a `schema_version`.

Times are "HH:MM:SS", the form the LLM reads in transcript.md. Both shapes are strict
and forbid unknown keys, so a misspelled field fails loudly instead of being dropped.
"""

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.summary import (
    ActionItem,
    Evidence,
    Highlight,
    SpeakerIdentity,
    StructuredSummary,
    Topic,
)
from minutes.formats.timestamps import format_hms, parse_hms

SCHEMA_VERSION = 1

Text = Annotated[str, Field(min_length=1)]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class EvidenceJson(_Model):
    at: Annotated[
        str,
        Field(
            pattern=r"^[0-9]+:[0-5][0-9]:[0-5][0-9]$",
            description="Timestamp (HH:MM:SS) of the transcript line the quote is copied from.",
        ),
    ]
    quote: Annotated[
        Text,
        Field(
            description="Words copied exactly from that one transcript line, a few words to "
            "one sentence, that show the item is really said."
        ),
    ]


class SpeakerJson(_Model):
    label: Annotated[
        Text, Field(description='A speaker label of the transcript, e.g. "Them (Speaker 2)".')
    ]
    name: Annotated[
        str | None,
        Field(
            description="The person's name, only if the transcript or my notes show it: "
            "someone addresses them by name right before they answer, they introduce "
            "themselves, a task is handed to them by name, or one of my notes names who took "
            "on something this label said. Null otherwise."
        ),
    ]
    role: Annotated[
        str | None,
        Field(
            description='What they do, if the transcript shows it ("design", "support"), or null.'
        ),
    ]
    evidence: Annotated[
        EvidenceJson | None,
        Field(
            description="The transcript line or note that shows the name; null when name is null."
        ),
    ]
    # Optional so summary.json files written before it still read.
    confidence: Annotated[
        Literal["high", "medium", "low"] | None,
        Field(
            description="How sure the name is: high when the line leaves no doubt (they are "
            "addressed by name and answer, or introduce themselves), medium when it is likely, "
            "low when it is a guess. Null when name is null."
        ),
    ] = None


class HighlightJson(_Model):
    note: Annotated[Text, Field(description="The user's note, as written.")]
    heading: Annotated[Text, Field(description="A short heading taken from the note.")]
    text: Annotated[
        Text,
        Field(
            description="What was said about the note around its time: numbers, names, "
            "what was decided and what was left open. Or that the transcript does not cover it."
        ),
    ]
    evidence: Annotated[
        EvidenceJson | None,
        Field(description="The line that best supports the text; null if not covered."),
    ]


class TopicJson(_Model):
    text: Annotated[
        Text, Field(description="One topic the notes missed, with what was decided or left open.")
    ]
    evidence: EvidenceJson


class ActionItemJson(_Model):
    owner: Annotated[
        Text,
        Field(
            description="Who committed: their name if the transcript shows it, else their label "
            '(e.g. "Them (Speaker 2)"); "Me" for the user.'
        ),
    ]
    task: Text
    due: Annotated[str | None, Field(description="The deadline as said, or null.")]
    evidence: Annotated[EvidenceJson, Field(description="The line where the task is taken on.")]


class SummaryDraft(_Model):
    title: Text
    language: Annotated[
        str,
        Field(
            pattern=r"^[a-z]{2}$",
            description='ISO 639-1 code of the language most of the meeting is in, e.g. "en".',
        ),
    ]
    speakers: Annotated[
        list[SpeakerJson],
        Field(description='Who each "Them" label is, worked out before the items below.'),
    ]
    tldr: Annotated[Text, Field(description="2-4 sentences.")]
    highlights: Annotated[list[HighlightJson], Field(description="One per note, in order.")]
    other_topics: list[TopicJson]
    action_items: list[ActionItemJson]


class SummaryFile(SummaryDraft):
    schema_version: Literal[1]


def summary_json_schema() -> dict[str, Any]:
    """The JSON Schema the LLM must follow."""
    return SummaryDraft.model_json_schema()


def decode_draft(text: str) -> StructuredSummary:
    """An LLM answer. Raises ValueError (pydantic's ValidationError is one)."""
    return _domain(SummaryDraft.model_validate_json(text))


def decode_summary(text: str) -> StructuredSummary:
    """summary.json. Raises ValueError."""
    return _domain(SummaryFile.model_validate_json(text))


def encode_summary(s: StructuredSummary) -> str:
    """Stable key order and real UTF-8, like the other JSON files."""

    def evidence(e: Evidence | None) -> dict[str, str] | None:
        return None if e is None else {"at": format_hms(e.at_ms), "quote": e.quote}

    data = {
        "schema_version": SCHEMA_VERSION,
        "title": s.title,
        "language": s.language,
        "speakers": [
            {
                "label": p.label,
                "name": p.name,
                "role": p.role,
                "evidence": evidence(p.evidence),
                "confidence": p.confidence,
            }
            for p in s.speakers
        ],
        "tldr": s.tldr,
        "highlights": [
            {"note": h.note, "heading": h.heading, "text": h.text, "evidence": evidence(h.evidence)}
            for h in s.highlights
        ],
        "other_topics": [
            {"text": t.text, "evidence": evidence(t.evidence)} for t in s.other_topics
        ],
        "action_items": [
            {"owner": a.owner, "task": a.task, "due": a.due, "evidence": evidence(a.evidence)}
            for a in s.action_items
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _domain(d: SummaryDraft) -> StructuredSummary:
    try:
        return StructuredSummary(
            title=d.title,
            language=d.language,
            tldr=d.tldr,
            highlights=tuple(
                Highlight(
                    h.note, h.heading, h.text, None if h.evidence is None else _evidence(h.evidence)
                )
                for h in d.highlights
            ),
            other_topics=tuple(Topic(t.text, _evidence(t.evidence)) for t in d.other_topics),
            action_items=tuple(
                ActionItem(a.owner, a.task, a.due, _evidence(a.evidence)) for a in d.action_items
            ),
            speakers=tuple(
                SpeakerIdentity(
                    p.label,
                    p.name,
                    p.role,
                    None if p.evidence is None else _evidence(p.evidence),
                    p.confidence,
                )
                for p in d.speakers
            ),
        )
    except ValueError as e:  # a blank quote that min_length let through
        raise ValueError(f"invalid summary: {e}") from e


def _evidence(e: EvidenceJson) -> Evidence:
    return Evidence(parse_hms(e.at), e.quote)
