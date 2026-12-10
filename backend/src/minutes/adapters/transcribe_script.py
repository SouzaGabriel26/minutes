"""`Transcriber` backed by today's `scripts/transcribe.sh` (macOS only: it needs
whisper.cpp and the models `setup.sh` installs).

The script deletes the audio once it has a transcript unless
`MINUTES_KEEP_AUDIO=1`, and resolves paths against its own folder after `cd`,
so it always gets both the variable and an absolute path.
"""

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from minutes.ports.transcriber import TranscriptionError

# A fixture is a few minutes of audio; Whisper on Apple Silicon runs it in well
# under real time. The limit only stops a hung run.
DEFAULT_TIMEOUT_S = 1_800

Runner = Callable[..., subprocess.CompletedProcess[str]]


class TranscribeScript:
    def __init__(
        self,
        script: Path,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        run: Runner = subprocess.run,  # injected so tests never start Whisper
    ) -> None:
        self._script = script
        self._timeout_s = timeout_s
        self._run = run

    def transcribe(self, folder: Path, language: str) -> None:
        command = ["/bin/bash", str(self._script), str(folder.resolve()), language]
        env = {**os.environ, "MINUTES_KEEP_AUDIO": "1"}
        try:
            result = self._run(
                command, capture_output=True, text=True, env=env, timeout=self._timeout_s
            )
        except FileNotFoundError as e:
            raise TranscriptionError(f"cannot run {self._script}: {e}") from e
        except subprocess.TimeoutExpired as e:
            raise TranscriptionError(f"{folder.name}: no transcript after {e.timeout:.0f} s") from e
        if result.returncode != 0:
            tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-5:])
            raise TranscriptionError(
                f"{folder.name}: transcribe.sh exited {result.returncode}: {tail}"
            )
