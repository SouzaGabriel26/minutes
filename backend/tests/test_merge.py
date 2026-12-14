"""The merge of both channels' Whisper segments and voice turns into transcript lines."""

from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.speaker import Speaker
from minutes.domain.transcript import ChunkTranscript, Segment, Turn, VoiceTurn
from minutes.transcription.merge import merge_transcript


def seg(channel: Channel, start: int, end: int, text: str) -> Segment:
    return Segment(channel, start, end, text)


def merge(segments: list[Segment], voices: list[VoiceTurn] | None = None) -> list[Turn]:
    by_channel = {
        AudioChunk(c, 0): ChunkTranscript("en", tuple(s for s in segments if s.channel == c))
        for c in Channel
    }
    return merge_transcript(by_channel.items(), voices or [])


def test_lines_close_together_from_one_speaker_are_joined() -> None:
    turns = merge(
        [
            seg(Channel.ME, 0, 1000, " Hello"),
            seg(Channel.ME, 3000, 4000, " there"),  # 2 s gap: same line
            seg(Channel.ME, 7000, 8000, " again"),  # 3 s gap: new line
        ]
    )
    assert turns == [Turn(0, Speaker.you(), "Hello there"), Turn(7000, Speaker.you(), "again")]


def test_echo_noise_and_whisper_loops_are_dropped() -> None:
    turns = merge(
        [
            seg(Channel.THEM, 0, 2000, " we ship on friday"),
            seg(Channel.ME, 500, 2500, " We ship on Friday."),  # the mic heard the speakers
            seg(Channel.ME, 10_000, 11_000, " [Music]"),
            seg(Channel.ME, 20_000, 21_000, " ok then"),
            seg(Channel.ME, 30_000, 31_000, " Then, OK."),  # same words within a minute
        ]
    )
    assert turns == [
        Turn(0, Speaker.them(), "we ship on friday"),
        Turn(20_000, Speaker.you(), "ok then"),
    ]


def test_remote_voices_are_numbered_in_order_of_appearance() -> None:
    voices = [VoiceTurn(0, 5000, 7), VoiceTurn(5000, 9000, 3), VoiceTurn(9000, 9500, None)]
    turns = merge(
        [
            seg(Channel.THEM, 0, 4000, " first"),
            seg(Channel.THEM, 5000, 8000, " second"),
            seg(Channel.THEM, 12_000, 13_000, " nobody"),  # no voice turn: plain Them
        ],
        voices,
    )
    assert [t.speaker for t in turns] == [Speaker.them(1), Speaker.them(2), Speaker.them()]


def test_a_single_remote_voice_has_no_number() -> None:
    turns = merge([seg(Channel.THEM, 0, 1000, " hi")], [VoiceTurn(0, 1000, 4)])
    assert turns == [Turn(0, Speaker.them(), "hi")]
