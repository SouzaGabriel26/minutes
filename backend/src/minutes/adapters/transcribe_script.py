"""`Transcriber` backed by today's `scripts/transcribe.sh` (macOS only: it needs
whisper.cpp and the models `setup.sh` installs).

The script deletes the audio once it has a transcript unless
`MINUTES_KEEP_AUDIO=1`, and resolves paths against its own folder after `cd`,
so it always gets both the variable and an absolute path.
"""

import os
import signal
import subprocess
from collections.abc import Callable
from pathlib import Path

from minutes.ports.transcriber import TranscriptionError

# A fixture is a few minutes of audio; Whisper on Apple Silicon runs it in well
# under real time. The limit only stops a hung run.
DEFAULT_TIMEOUT_S = 1_800

Runner = Callable[..., subprocess.CompletedProcess[str]]


def run_in_group(
    command: list[str], *, env: dict[str, str], timeout: float
) -> subprocess.CompletedProcess[str]:
    """Runs `command` in its own process group and, on timeout or interrupt, kills the whole
    group, as the app's Cancel does: killing bash alone would leave whisper-cli
    writing into a folder the next run deletes."""
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except BaseException:
            # Timeout, or Ctrl-C: the child runs in its own session, so the
            # terminal's SIGINT never reaches it.
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


class TranscribeScript:
    def __init__(
        self,
        script: Path,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        run: Runner = run_in_group,  # injected so tests never start Whisper
    ) -> None:
        self._script = script
        self._timeout_s = timeout_s
        self._run = run

    def transcribe(self, folder: Path, language: str) -> None:
        command = ["/bin/bash", str(self._script), str(folder.resolve()), language]
        env = {**os.environ, "MINUTES_KEEP_AUDIO": "1"}
        try:
            result = self._run(command, env=env, timeout=self._timeout_s)
        except FileNotFoundError as e:
            raise TranscriptionError(f"cannot run {self._script}: {e}") from e
        except subprocess.TimeoutExpired as e:
            raise TranscriptionError(f"{folder.name}: no transcript after {e.timeout:.0f} s") from e
        if result.returncode != 0:
            tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-5:])
            raise TranscriptionError(
                f"{folder.name}: transcribe.sh exited {result.returncode}: {tail}"
            )
