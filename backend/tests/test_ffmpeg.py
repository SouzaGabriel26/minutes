"""The ffmpeg converter for legacy .caf recordings, against a fake ffmpeg."""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.ffmpeg import FFmpeg
from minutes.ports.audio_converter import AudioConverter
from minutes.ports.transcriber import TranscriptionError


def test_converts_with_transcribe_sh_flags_into_any_name() -> None:
    calls: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    converter: AudioConverter = FFmpeg("/bin/ffmpeg", run)
    converter.to_wav(Path("/m/audio/me.0.caf"), Path("/m/audio/.me.0.wav.tmp"))
    assert calls == [
        [
            "/bin/ffmpeg",
            *"-nostdin -loglevel error -y -i /m/audio/me.0.caf".split(),
            *"-ac 1 -ar 16000 -c:a pcm_s16le -f wav /m/audio/.me.0.wav.tmp".split(),
        ]
    ]


def test_a_failure_names_the_file() -> None:
    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, "", "header\nInvalid data found")

    with pytest.raises(TranscriptionError, match="convert me.0.caf: Invalid data found"):
        FFmpeg("/bin/ffmpeg", run).to_wav(Path("me.0.caf"), Path("out"))


def test_missing_ffmpeg_says_run_setup() -> None:
    with pytest.raises(TranscriptionError, match="Missing ffmpeg — run setup.sh"):
        FFmpeg("ffmpeg").check_installed()
