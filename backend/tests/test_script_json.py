import json
from dataclasses import replace
from datetime import date

import pytest

from conftest import sample_draft, sample_draft_json
from minutes.domain.script import MeetingKind, MeetingScript
from minutes.formats.script_json import (
    decode_draft,
    decode_script,
    draft_json_schema,
    encode_script,
)


def test_draft_decodes_with_case_fields(script: MeetingScript) -> None:
    decoded = decode_draft(
        sample_draft_json(),
        id="sample-pt",
        kind=MeetingKind.ONE_ON_ONE,
        language="pt",
        on=date(2026, 11, 16),
    )
    assert decoded == script


def test_script_round_trips(script: MeetingScript) -> None:
    assert decode_script(encode_script(script)) == script


def test_round_trip_keeps_turn_times(script: MeetingScript) -> None:
    timed = replace(script, turns=(replace(script.turns[0], start_ms=0, end_ms=2300),))
    assert decode_script(encode_script(timed)).turns[0].end_ms == 2300


def test_encoded_file_is_readable_utf8(script: MeetingScript) -> None:
    text = encode_script(script)
    assert "lançamento" in text  # not ç
    data = json.loads(text)
    assert data["schema_version"] == 1
    assert data["kind"] == "one_on_one"
    assert data["action_items"][0]["due"] == "2026-11-19"
    assert "start_ms" not in data["turns"][0]  # omitted until the audio exists
    assert "overlaps_previous" not in data["turns"][0]
    assert data["turns"][2]["overlaps_previous"] is True


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(extra="field"),  # unknown keys are errors
        lambda d: d["turns"][0].update(overlaps_previous="yes"),  # strict: no coercion
        lambda d: d["turns"][0].update(id="1"),  # ids are t1, t2, ...
        lambda d: d["participants"][0].update(id="Ana"),  # slugs are lowercase
        lambda d: d["action_items"][0].update(due="next friday"),
        lambda d: d["decisions"][0].update(quote=""),
        lambda d: d.update(participants=d["participants"][:1]),
    ],
)
def test_invalid_drafts_raise_value_error(change) -> None:  # type: ignore[no-untyped-def]
    draft = sample_draft()
    change(draft)
    with pytest.raises(ValueError):
        decode_draft(
            json.dumps(draft), id="x", kind=MeetingKind.DAILY, language="en", on=date.today()
        )


def test_file_requires_case_fields() -> None:
    with pytest.raises(ValueError):
        decode_script(sample_draft_json())  # a draft is not a file


def test_draft_schema_is_closed_for_structured_output() -> None:
    schema = draft_json_schema()
    assert schema["additionalProperties"] is False
    assert {"turns", "decisions", "action_items", "notes"} <= set(schema["required"])
