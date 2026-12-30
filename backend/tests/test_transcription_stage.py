import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.transcript import ChunkTranscript, Segment
from minutes.ports.chunk_transcriber import ChunkAudio, Log, TranscribedChunk
from minutes.ports.transcriber import TranscriptionError
from minutes.transcription.stage import transcribe_audio


class FakeRecognizer:
    model = "fake"

    def __init__(self) -> None:
        self.seen: list[ChunkAudio] = []

    def transcribe(
        self, audio: Sequence[ChunkAudio], language: str, log: Log
    ) -> list[TranscribedChunk]:
        self.seen = list(audio)
        log("STATUS Transcribing")
        return [
            TranscribedChunk(
                a.chunk,
                ChunkTranscript(
                    language,
                    (Segment(a.chunk.channel, a.chunk.offset_ms, a.chunk.offset_ms + 900, " oi"),),
                ),
                ((0, 1), (2, 3), (4, 5)),
            )
            for a in audio
        ]


def meeting(root: Path, *wavs: str) -> Path:
    folder = root / "m"
    (folder / "audio").mkdir(parents=True)
    meta = {"title": "m", "startedAt": "2026-12-01T10:00:00Z", "language": "pt"}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    for name in wavs:
        (folder / "audio" / name).touch()
    return folder


def test_every_chunk_in_order_is_saved_next_to_its_wav(tmp_path: Path) -> None:
    folder = meeting(tmp_path, "them.95000.wav", "them.5000.wav", "me.0.wav", "x.wav")
    recognizer, lines = FakeRecognizer(), []
    transcribe_audio(LocalFolderRepository(tmp_path), "m", recognizer, "pt", lines.append)
    assert [a.path.name for a in recognizer.seen] == ["me.0.wav", "them.5000.wav", "them.95000.wav"]
    assert lines == [
        "STATUS Transcribing",
        "me.0.wav: 3 speech clips, 1 segments, language pt",
        "them.5000.wav: 3 speech clips, 1 segments, language pt",
        "them.95000.wav: 3 speech clips, 1 segments, language pt",
    ]
    saved = json.loads((folder / "audio" / "them.5000.json").read_text(encoding="utf-8"))
    assert saved == {
        "language": "pt",
        "transcription": [{"offsets": {"from": 0, "to": 900}, "text": " oi"}],
    }
    repo = LocalFolderRepository(tmp_path)
    assert repo.load_chunk_transcript("m", AudioChunk(Channel.ME, 0)) is not None


def test_no_audio_fails_like_the_script(tmp_path: Path) -> None:
    meeting(tmp_path, "notes.txt")
    with pytest.raises(TranscriptionError, match="No audio found in audio/"):
        transcribe_audio(LocalFolderRepository(tmp_path), "m", FakeRecognizer(), "pt", print)
