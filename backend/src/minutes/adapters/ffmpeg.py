"""`AudioConverter` over ffmpeg, with the flags `scripts/transcribe.sh` uses."""

import subprocess
from collections.abc import Callable
from pathlib import Path

from minutes.adapters.claude_cli import find_executable
from minutes.ports.transcriber import TranscriptionError

# A few minutes of audio converts in a second or two; the limit only stops a hung tool.
TIMEOUT_S = 600

Runner = Callable[..., subprocess.CompletedProcess[str]]


class FFmpeg:
    """Implements `minutes.ports.audio_converter.AudioConverter`."""

    def __init__(
        self,
        executable: str | None = None,  # default: found on PATH and Homebrew's folders
        run: Runner = subprocess.run,  # injected so tests never start ffmpeg
    ) -> None:
        self._ffmpeg = executable or find_executable("ffmpeg")
        self._run = run

    def check_installed(self) -> None:
        if not Path(self._ffmpeg).is_absolute():
            raise TranscriptionError("Missing ffmpeg — run setup.sh")

    def to_wav(self, source: Path, target: Path) -> None:
        # `-f wav`: the target is a temp name ffmpeg can't infer the format from.
        command = [
            self._ffmpeg,
            *("-nostdin", "-loglevel", "error", "-y", "-i", str(source)),
            *("-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", str(target)),
        ]
        try:
            done = self._run(command, capture_output=True, text=True, timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired as e:
            raise TranscriptionError(f"ffmpeg: no answer after {TIMEOUT_S} s") from e
        if done.returncode != 0:
            detail = (done.stderr + done.stdout).strip()
            last = detail.splitlines()[-1] if detail else f"exit {done.returncode}"
            raise TranscriptionError(f"ffmpeg could not convert {source.name}: {last}")
