"""The ported merge against `scripts/merge.py`: both must write the same
transcript.md from the same `audio/*.json` and turns.json."""

import importlib.util
import json
import random
import types
from pathlib import Path

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.speaker import Speaker
from minutes.domain.transcript import ChunkTranscript, Segment, Turn, VoiceTurn
from minutes.transcription.merge import merge_transcript

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "merge.py"
META = {"title": "Weekly", "startedAt": "2026-12-01T10:00:00Z", "language": "auto"}


def load_script() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("merge_script_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def random_meeting(folder: Path, rng: random.Random) -> None:
    """Whisper files and voice turns with every case merge.py handles: echoes, loops,
    noise markers, equal start times across files, ties between voices, unlinked voices."""
    vocabulary = ["ship", "friday", "ok", "then", "we", "test", "the", "app", "não", "é"]
    audio = folder / "audio"
    (audio / "speakers").mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps(META), encoding="utf-8")
    for channel in ("me", "them"):
        for offset in (0, 5000, 300_000, 95_000):
            items = []
            for _ in range(rng.randint(0, 25)):
                start = rng.randrange(0, 200_000, 250)
                text = " " + " ".join(rng.choices(vocabulary, k=rng.randint(1, 4)))
                text = rng.choice([text, text, text.upper(), " [Music]", " (silence)", "  "])
                items.append(
                    {
                        "offsets": {"from": start, "to": start + rng.randrange(0, 6000, 250)},
                        "text": text,
                    }
                )
            data = {"language": "en", "transcription": items}
            (audio / f"{channel}.{offset}.json").write_text(json.dumps(data), encoding="utf-8")
    voices = []
    for _ in range(rng.randint(0, 40)):
        start = rng.randrange(0, 500_000, 500)
        end = start + rng.randrange(0, 8000, 500)
        voices.append({"start": start, "end": end, "speaker": rng.choice([0, 1, 2, None])})
    if voices:
        (audio / "speakers" / "turns.json").write_text(json.dumps(voices), encoding="utf-8")


@pytest.mark.parametrize("seed", range(40))
def test_writes_what_merge_py_writes(
    tmp_path: Path, seed: int, capsys: pytest.CaptureFixture[str]
) -> None:
    script_folder, port_folder = tmp_path / "script" / "m", tmp_path / "port" / "m"
    random_meeting(script_folder, random.Random(seed))
    random_meeting(port_folder, random.Random(seed))

    load_script().main(str(script_folder))
    capsys.readouterr()

    repo = LocalFolderRepository(port_folder.parent)
    chunks = [(c, repo.load_chunk_transcript("m", c)) for c in repo.transcribed_chunks("m")]
    turns = merge_transcript(
        [(c, t) for c, t in chunks if t is not None], repo.load_voice_turns("m") or []
    )
    repo.save_transcript("m", turns)

    expected = (script_folder / "transcript.md").read_text(encoding="utf-8")
    assert (port_folder / "transcript.md").read_text(encoding="utf-8") == expected
