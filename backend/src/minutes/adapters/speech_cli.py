"""`VoiceEngine` over the `speech` command-line tool, as `scripts/diarize.py` runs it
(macOS: setup.sh installs it).

- `speech diarize --engine community1` (pyannote Community-1 on Core ML) splits a
  file into turns by local speaker. One 5-minute file at a time keeps the peak
  memory near 550 MB, however long the meeting: diarizing a whole 2-hour meeting
  at once peaked at 4.5 GB.
- `speech embed-speaker` turns a speaker's audio into a voice embedding
  (WeSpeaker, 256 numbers).

`speech` needs the network every time it starts, even with its models cached: it
resolves each model against the Hugging Face Hub, retrying for ~2 minutes (5, 15, 30
and 60 s) before it falls back to the cache or fails, and the diarize and
embed-speaker commands have no offline flag. So before its first run the adapter
checks, in a few seconds, that the Hub answers at all; when it does not, voice
separation stops at once instead of waiting ~2 minutes per call.
"""

import os
import socket
import subprocess
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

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
HUB = "https://huggingface.co"  # where speech resolves its models; HF_ENDPOINT overrides it
REACH_TIMEOUT_S = 3.0
# Community-1's cap on the speakers of one file. Older speech builds lack the flag.
MAX_SPEAKERS = "--max-speakers"


def hub_reachable(timeout_s: float = REACH_TIMEOUT_S) -> bool:
    """Whether a connection to the Hub (or the HF_ENDPOINT mirror, or the HTTPS proxy,
    that speech uses) opens."""
    # Behind a proxy, speech connects to the proxy, not to the Hub: check that instead.
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    url = urlparse(proxy.strip() if proxy else os.environ.get("HF_ENDPOINT", "").strip() or HUB)
    host = url.hostname or "huggingface.co"
    port = url.port or (80 if url.scheme == "http" else 443)
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


Runner = Callable[..., subprocess.CompletedProcess[str]]


class SpeechCLI:
    """Implements `minutes.ports.voice_engine.VoiceEngine`."""

    def __init__(
        self,
        executable: str | None = None,  # default: found on PATH and Homebrew's folders
        run: Runner = subprocess.run,  # injected so tests never start speech
        timeout_s: float = TIMEOUT_S,
        reachable: Callable[[], bool] = hub_reachable,  # injected so tests stay offline
    ) -> None:
        self._speech = executable or find_executable("speech")
        self._run = run
        self._timeout_s = timeout_s
        self._reachable = reachable
        self._online: bool | None = None  # checked once, before the first run
        self._max_speakers_flag = True  # until speech says it does not know it

    def available(self) -> bool:
        return Path(self._speech).is_absolute()

    def diarize(self, wav: Path, max_speakers: int | None = None) -> list[LocalTurn]:
        if max_speakers is not None and self._max_speakers_flag:
            try:
                args = [*DIARIZE, MAX_SPEAKERS, str(max_speakers), str(wav)]
                return decode_diarization(self._output(args))
            except ValueError as error:
                # An older speech rejects the flag and ends its output with its usage
                # text. Any other failure (a crash, odd output) is this file's alone,
                # and must not cost the flag for the files after it.
                if "Usage" not in str(error) and MAX_SPEAKERS not in str(error):
                    raise
                turns = decode_diarization(self._output([*DIARIZE, str(wav)]))
                self._max_speakers_flag = False
                return turns
        return decode_diarization(self._output([*DIARIZE, str(wav)]))

    def embed(self, wav: Path) -> list[float]:
        return decode_embedding(self._output([*EMBED, str(wav)]))

    def _output(self, args: list[str]) -> str:
        """speech prints progress lines on stdout before the JSON."""
        if self._online is None:
            self._online = self._reachable()
        if not self._online:
            raise VoiceEngineUnavailableError("no network: speech needs it to start")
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
