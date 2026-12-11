import json

import pytest

from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.transcript import ChunkTranscript, Segment
from minutes.formats.whisper_json import decode_whisper, decode_whisper_cli, encode_whisper

WHISPER = """{
 "language": "en",
 "transcription": [
  {
   "offsets": {
    "from": 100,
    "to": 2500
   },
   "text": " Hello there."
  },
  {
   "offsets": {
    "from": 3000,
    "to": 4000
   },
   "text": "[Music]"
  }
 ]
}"""
CHUNK = AudioChunk(Channel.THEM, 5000)
SEGMENTS = (
    Segment(Channel.THEM, 5100, 7500, " Hello there."),
    Segment(Channel.THEM, 8000, 9000, "[Music]"),
)
TRANSCRIPT_EN = ChunkTranscript("en", SEGMENTS)


def test_decode_whisper_shifts_to_meeting_timeline_and_keeps_text() -> None:
    assert decode_whisper(WHISPER, CHUNK) == TRANSCRIPT_EN


def test_encode_whisper_matches_transcribe_py_and_roundtrips() -> None:
    assert encode_whisper(TRANSCRIPT_EN, CHUNK) == WHISPER
    assert decode_whisper(encode_whisper(TRANSCRIPT_EN, CHUNK), CHUNK) == TRANSCRIPT_EN


def test_whisper_read_then_rewrite_is_identity() -> None:
    assert encode_whisper(decode_whisper(WHISPER, CHUNK), CHUNK) == WHISPER


@pytest.mark.parametrize(
    "transcript",
    [
        ChunkTranscript("en", (Segment(Channel.ME, 5100, 5200, "x"),)),  # wrong channel
        ChunkTranscript("en", (Segment(Channel.THEM, 4000, 5200, "x"),)),  # before the chunk
    ],
)
def test_encode_whisper_rejects_foreign_segments(transcript: ChunkTranscript) -> None:
    with pytest.raises(ValueError):
        encode_whisper(transcript, CHUNK)


def test_decode_whisper_ignores_extra_keys_and_missing_transcription() -> None:
    assert decode_whisper('{"language": "en"}', CHUNK) == ChunkTranscript("en", ())
    extra = (
        '{"language": "pt", "systeminfo": "x", "transcription":'
        ' [{"offsets": {"from": 1, "to": 2}, "text": "a", "tokens": []}]}'
    )
    assert decode_whisper(extra, CHUNK) == ChunkTranscript(
        "pt", (Segment(Channel.THEM, 5001, 5002, "a"),)
    )


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{",
        '{"transcription": [{"text": "a"}]}',
        '{"transcription": [{"offsets": {"from": 1}}]}',
    ],
)
def test_decode_whisper_rejects_malformed(text: str) -> None:
    with pytest.raises(ValueError):
        decode_whisper(text, CHUNK)


def test_decode_whisper_cli_reads_whisper_cli_own_output() -> None:
    text = json.dumps(
        {
            "systeminfo": "AVX = 0",
            "result": {"language": "pt"},
            "transcription": [
                {
                    "timestamps": {"from": "00:00:00,000", "to": "00:00:01,500"},
                    "offsets": {"from": 0, "to": 1500},
                    "text": " Olá",
                }
            ],
        }
    )
    assert decode_whisper_cli(text) == [(0, 1500, " Olá")]
    assert decode_whisper_cli('{"result": {"language": "en"}}') == []
