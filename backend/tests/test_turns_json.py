import pytest

from minutes.domain.transcript import VoiceTurn
from minutes.formats.turns_json import decode_turns, encode_turns

TURNS_JSON = (
    '[{"start": 0, "end": 1500, "speaker": 0}, {"start": 1500, "end": 3000, "speaker": null}]'
)
VOICE_TURNS = [VoiceTurn(0, 1500, 0), VoiceTurn(1500, 3000, None)]


def test_turns_roundtrip_with_null_speaker() -> None:
    assert decode_turns(TURNS_JSON) == VOICE_TURNS
    assert encode_turns(VOICE_TURNS) == TURNS_JSON
    assert decode_turns("[]") == []


@pytest.mark.parametrize(
    "text",
    [
        "{}",
        '[{"start": 1, "end": 2}]',
        '[{"start": "a", "end": 2, "speaker": 1}]',
        '[{"start": "5", "end": 6, "speaker": 1}]',  # strict: no str -> int coercion
        '[{"start": 5, "end": 6, "speaker": true}]',  # strict: bool is not an int
        '[{"start": 9, "end": 6, "speaker": 1}]',
    ],
)
def test_turns_reject_malformed(text: str) -> None:
    with pytest.raises(ValueError):
        decode_turns(text)
