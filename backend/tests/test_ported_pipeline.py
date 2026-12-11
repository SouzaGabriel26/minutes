import json
import subprocess
import wave
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from minutes.evals.ported_pipeline import PortedPipeline
from minutes.ports.chunk_transcriber import ChunkAudio, Log, TranscribedChunk
from minutes.ports.transcriber import Transcriber, TranscriptionError


class NoSpeech:
    def __init__(self) -> None:
        self.language = ""

    def transcribe(
        self, audio: Sequence[ChunkAudio], language: str, log: Log
    ) -> list[TranscribedChunk]:
        self.language = language
        return []


class FakeRun:
    def __init__(self, failing: str | None = None) -> None:
        self.failing = failing
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((cmd, kwargs))
        code = 1 if Path(cmd[2]).name == self.failing else 0
        return subprocess.CompletedProcess(cmd, code, "", "Traceback: boom")


def meeting(root: Path) -> Path:
    folder = root / "case"
    (folder / "audio").mkdir(parents=True)
    with wave.open(str(folder / "audio" / "me.0.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16_000)
        w.writeframes(bytes(32_000))
    meta = {"title": "case", "startedAt": "2026-12-01T10:00:00Z", "language": "en"}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def pipeline(run: FakeRun, recognizer: NoSpeech | None = None) -> PortedPipeline:
    return PortedPipeline(
        recognizer or NoSpeech(), Path("/repo/scripts"), canceller=lambda: None, run=run
    )


def test_ported_stages_then_the_remaining_scripts(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    run, recognizer = FakeRun(), NoSpeech()
    p: Transcriber = pipeline(run, recognizer)
    p.transcribe(folder, "en")
    assert recognizer.language == "en"
    assert [c[0] for c in run.calls] == [
        ["/usr/bin/python3", "-I", f"/repo/scripts/{name}", str(folder.resolve())]
        for name in ("diarize.py", "merge.py")
    ]
    assert "/opt/homebrew/bin" in run.calls[0][1]["env"]["PATH"]


def test_voice_separation_is_optional_but_the_merge_is_not(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    pipeline(FakeRun("diarize.py")).transcribe(folder, "en")
    with pytest.raises(TranscriptionError, match="merge.py exited 1: Traceback: boom"):
        pipeline(FakeRun("merge.py")).transcribe(folder, "en")


def test_a_failed_stage_is_a_transcription_error(tmp_path: Path) -> None:
    with pytest.raises(TranscriptionError, match="No audio found"):
        folder = meeting(tmp_path)
        (folder / "audio" / "me.0.wav").unlink()
        pipeline(FakeRun()).transcribe(folder, "en")
