"""summary.json: the LLM's draft, the file, and the domain types between them."""

import json

import pytest

from minutes.domain.summary import (
    ActionItem,
    Evidence,
    Highlight,
    SpeakerIdentity,
    StructuredSummary,
    Topic,
)
from minutes.formats.summary_json import (
    decode_draft,
    decode_summary,
    encode_summary,
    summary_json_schema,
)

SUMMARY = StructuredSummary(
    title="Sync",
    language="en",
    tldr="Ships Friday.",
    highlights=(
        Highlight("ship date", "Ship date", "Friday, tests by Thursday.", Evidence(5000, "Yes")),
        Highlight("budget", "Budget", "Not covered in the transcript.", None),
    ),
    other_topics=(Topic("Hiring is paused.", Evidence(3_723_000, "hiring is paused")),),
    action_items=(
        ActionItem(
            "Them (Speaker 1)", "Finish the tests", "Thursday", Evidence(5000, "I'll finish")
        ),
    ),
    speakers=(
        SpeakerIdentity("Them (Speaker 1)", "Ana", "design", Evidence(4000, "Ana, your update?")),
        SpeakerIdentity("Them (Speaker 2)", None, None, None),
    ),
)


def draft(**changes: object) -> dict[str, object]:
    data = json.loads(encode_summary(SUMMARY))
    del data["schema_version"]
    data.update(changes)
    return data


def test_round_trip() -> None:
    text = encode_summary(SUMMARY)
    assert decode_summary(text) == SUMMARY
    assert json.loads(text)["action_items"][0]["evidence"] == {
        "at": "00:00:05",
        "quote": "I'll finish",
    }
    assert json.loads(text)["other_topics"][0]["evidence"]["at"] == "01:02:03"


def test_encode_keeps_utf8() -> None:
    s = StructuredSummary("Reunião", "pt", "Lançamento.", (), (), ())
    assert "Reunião" in encode_summary(s)


def test_the_draft_has_no_schema_version() -> None:
    assert decode_draft(json.dumps(draft())) == SUMMARY
    with pytest.raises(ValueError):
        decode_summary(json.dumps(draft()))


@pytest.mark.parametrize(
    "changes",
    [
        {"language": "english"},
        {"tldr": ""},
        {"extra": 1},
        {"action_items": [{"owner": "Me", "task": "x", "due": None}]},  # no evidence
        {"other_topics": [{"text": "x", "evidence": {"at": "5", "quote": "x"}}]},
        {"other_topics": [{"text": "x", "evidence": {"at": "00:00:05", "quote": "   "}}]},
    ],
)
def test_rejects_a_malformed_draft(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        decode_draft(json.dumps(draft(**changes)))


def test_schema_names_every_section() -> None:
    schema = summary_json_schema()
    assert set(schema["required"]) == {
        "title",
        "language",
        "speakers",
        "tldr",
        "highlights",
        "other_topics",
        "action_items",
    }
    assert "schema_version" not in schema["properties"]
