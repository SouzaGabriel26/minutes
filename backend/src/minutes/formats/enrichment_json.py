"""enrichment.json: the meeting's type and a sentence of context per chunk
(`domain/enrichment.py`).

    {"schema_version": 1,
     "type": {"name": "planning", "source": "llm"},
     "contexts": [{"chunk": "3f0c9a1b2c4d5e6f", "text": "Rafael and Priya on ..."}]}

`EnrichmentDraft` is what the LLM is asked for: there a chunk is its number in the
prompt, which is easier to copy than a key.
"""

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from minutes.domain.enrichment import Enrichment, MeetingType

SCHEMA_VERSION = 1

Text = Annotated[str, Field(min_length=1)]


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class TypeJson(_Model):
    name: Text
    source: Literal["llm", "user"]


class ContextJson(_Model):
    chunk: Text
    text: Text


class EnrichmentFile(_Model):
    schema_version: Literal[1]
    type: TypeJson | None
    contexts: list[ContextJson]


class ChunkContextDraft(_Model):
    chunk: Annotated[int, Field(description="The chunk's number.")]
    context: Annotated[
        str, Field(description="One sentence that says what this chunk is about, on its own.")
    ]


class EnrichmentDraft(_Model):
    type: Annotated[Text, Field(description="The meeting's type, one to three words.")]
    contexts: Annotated[
        list[ChunkContextDraft], Field(description="One per chunk, in order, none left out.")
    ]


def enrichment_json_schema() -> dict[str, Any]:
    return EnrichmentDraft.model_json_schema()


def decode_enrichment_draft(text: str) -> tuple[str, dict[int, str]]:
    """The type and the contexts by chunk number. Raises ValueError."""
    draft = EnrichmentDraft.model_validate_json(text)
    return draft.type, {c.chunk: c.context for c in draft.contexts}


def decode_enrichment(text: str) -> Enrichment:
    """Raises ValueError."""
    model = EnrichmentFile.model_validate_json(text)
    return Enrichment(
        None if model.type is None else MeetingType(model.type.name, model.type.source),
        {c.chunk: c.text for c in model.contexts},
    )


def encode_enrichment(enrichment: Enrichment) -> str:
    kind = enrichment.type
    data = {
        "schema_version": SCHEMA_VERSION,
        "type": None if kind is None else {"name": kind.name, "source": kind.source},
        "contexts": [{"chunk": key, "text": text} for key, text in enrichment.contexts.items()],
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
