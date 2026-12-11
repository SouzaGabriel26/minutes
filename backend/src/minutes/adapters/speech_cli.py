"""`VoiceEngine` over the `speech` command-line tool, as `scripts/diarize.py` runs it
(macOS: setup.sh installs it).

- `speech diarize --engine community1` (pyannote Community-1 on Core ML) splits a
  file into turns by local speaker. One 5-minute file at a time keeps the peak
  memory near 550 MB, however long the meeting: diarizing a whole 2-hour meeting
  at once peaked at 4.5 GB.
- `speech embed-speaker` turns a speaker's audio into a voice embedding
  (WeSpeaker, 256 numbers).

`speech` needs the network every time it starts, even with its models cached:
offline it retries for ~2 minutes and fails, which is reported as unavailable.
"""

import subprocess
from collections.abc import Callable
from pathlib import Path

from minutes.adapters.claude_cli import find_executable
from minutes.domain.voices import LocalTurn
from minutes.formats.speech_json import decode_diarization, decode_embedding
from minutes.ports.voice_engine import VoiceEngineUnavailableError

NICE = ["nice", "-n", "10"]  # a background job: the user's calls come first
# The default engine got 48% DER on our test meeting, Community-1 9%.
DIARIZE = ["diarize", "--engine", "community1", "--json"]
EMBED = ["embed-speaker", "--engine", "mlx", "--json"]
# A 5-minute file diarizes in ~20 s; offline, speech gives up after ~2 min of retries.
TIMEOUT_S = 300

Runner = Callable[..., subprocess.CompletedProcess[str]]


class SpeechCLI:
    """Implements `minutes.ports.voice_engine.VoiceEngine`."""

    def __init__(
        self,
        executable: str | None = None,  # default: found on PATH and Homebrew's folders
        run: Runner = subprocess.run,  # injected so tests never start speech
        timeout_s: float = TIMEOUT_S,
    ) -> None:
        self._speech = executable or find_executable("speech")
        self._run = run
        self._timeout_s = timeout_s

    def available(self) -> bool:
        return Path(self._speech).is_absolute()

    def diarize(self, wav: Path) -> list[LocalTurn]:
        return decode_diarization(self._output([*DIARIZE, str(wav)]))

    def embed(self, wav: Path) -> list[float]:
        return decode_embedding(self._output([*EMBED, str(wav)]))

    def _output(self, args: list[str]) -> str:
        """speech prints progress lines on stdout before the JSON."""
        command = [*NICE, self._speech, *args]
        try:
            done = self._run(command, capture_output=True, text=True, timeout=self._timeout_s)
        except subprocess.TimeoutExpired:
            raise VoiceEngineUnavailableError(f"no answer after {self._timeout_s:g} s") from None
        if done.returncode != 0:
            detail = (done.stderr + done.stdout).strip()
            if "download" in detail.lower():
                # failedToDownload: speech checks Hugging Face at every start.
                raise VoiceEngineUnavailableError("it needs the network to start")
            raise ValueError(detail.splitlines()[-1] if detail else f"exit {done.returncode}")
        return done.stdout
