"""`VoiceEngine` over the `speech` command-line tool, as `scripts/diarize.py` runs it
(macOS: setup.sh installs it).

- `speech diarize --engine community1` (pyannote Community-1 on Core ML) splits a
  file into turns by local speaker. One 5-minute file at a time keeps the peak
  memory near 550 MB, however long the meeting: diarizing a whole 2-hour meeting
  at once peaked at 4.5 GB.
- `speech embed-speaker` turns a speaker's audio into a voice embedding
  (WeSpeaker, 256 numbers).

`speech` checks its models against the Hugging Face Hub every time it starts, even
with them cached, so it runs against a local `HubMirror` that remembers the Hub's
answers: a long meeting no longer reaches the Hub's request limit, and once the models
are downloaded the network is not needed. Before that, offline, `speech` retries for ~2
minutes (5, 15, 30 and 60 s) and fails. So when the mirror has nothing saved, the
adapter first checks, in a few seconds, that the Hub answers at all; when it does not,
voice separation stops at once instead of waiting ~2 minutes per call.
"""

import os
import socket
import subprocess
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

from minutes.adapters.claude_cli import find_executable
from minutes.adapters.hub_mirror import HubMirror, hub_endpoint
from minutes.domain.voices import LocalTurn
from minutes.formats.speech_json import decode_diarization, decode_embedding
from minutes.ports.voice_engine import VoiceEngineUnavailableError

NICE = ["nice", "-n", "10"]  # a background job: the user's calls come first
# The default engine got 48% DER on our test meeting, Community-1 9%.
DIARIZE = ["diarize", "--engine", "community1", "--json"]
EMBED = ["embed-speaker", "--engine", "mlx", "--json"]
# A 5-minute file diarizes in ~20 s; offline, speech gives up after ~2 min of retries.
TIMEOUT_S = 300
REACH_TIMEOUT_S = 3.0
# How speech says it could not get or load a model: it prints its error cases as Swift
# writes them, for example `Error: networkUnavailable(modelId: "...", ...)`.
NO_MODELS = (
    "failedToDownload(",
    "networkUnavailable(",
    "stalled(",
    "checksumMismatch(",
    "invalidRemoteFileName(",
    "invalidBundle(",
    "modelLoadFailed(",
    "noWeightsFound(",
    "weightLoadingFailed(",
)


def hub_reachable(timeout_s: float = REACH_TIMEOUT_S) -> bool:
    """Whether a connection to the Hub (or the HF_ENDPOINT mirror, or the HTTPS proxy,
    that the models come from) opens."""
    # Behind a proxy, the connection is to the proxy, not to the Hub: check that instead.
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    url = urlparse(proxy.strip() if proxy else hub_endpoint())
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
        hub: HubMirror | None = None,
    ) -> None:
        self._speech = executable or find_executable("speech")
        self._run = run
        self._timeout_s = timeout_s
        self._reachable = reachable
        self._hub = hub or HubMirror()
        self._can_start: bool | None = None  # checked once, before the first run

    def available(self) -> bool:
        return Path(self._speech).is_absolute()

    def diarize(self, wav: Path) -> list[LocalTurn]:
        return decode_diarization(self._output([*DIARIZE, str(wav)]))

    def embed(self, wav: Path) -> list[float]:
        return decode_embedding(self._output([*EMBED, str(wav)]))

    def _output(self, args: list[str]) -> str:
        """speech prints progress lines on stdout before the JSON."""
        if self._can_start is None:
            self._can_start = self._hub.has_listings() or self._reachable()
        if not self._can_start:
            raise VoiceEngineUnavailableError("no network: speech needs it to get its models")
        command = [*NICE, self._speech, *args]
        try:
            done = self._run(
                command,
                capture_output=True,
                text=True,
                timeout=self._timeout_s,
                env={**os.environ, "HF_ENDPOINT": self._hub.url()},
            )
        except subprocess.TimeoutExpired:
            raise VoiceEngineUnavailableError(f"no answer after {self._timeout_s:g} s") from None
        if done.returncode != 0:
            # speech prints its error on stdout, after the progress lines; a crash or a
            # wrong option is on stderr.
            lines = (done.stdout + "\n" + done.stderr).strip().splitlines()
            errors = [line for line in lines if line.startswith("Error: ")]
            reason = (errors or lines or [f"exit {done.returncode}"])[-1]
            if any(case in reason for case in NO_MODELS):
                # Every other file would fail the same way.
                raise VoiceEngineUnavailableError(f"it could not get its models: {reason}")
            raise ValueError(reason)
        return done.stdout
