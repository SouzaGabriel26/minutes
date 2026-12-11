"""A `Transcriber` for `minutes eval transcription --transcriber backend`: the
stages ported so far, then the scripts not yet ported.

Audio preparation (#16) and speech to text (#17) run in-process; voice
separation and the merge still run `scripts/diarize.py` and `scripts/merge.py`
on the Python the app uses, as transcribe.sh does, until #18 ports them and
wires up `minutes transcribe`. Audio is always kept, as with
`MINUTES_KEEP_AUDIO=1`, and legacy `.caf` audio is not converted: the rendered
fixtures have none, but `minutes transcribe` must convert it as transcribe.sh does."""

import os
import subprocess
import wave
from collections.abc import Callable
from pathlib import Path

from minutes.adapters.claude_cli import EXTRA_PATH
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.speexdsp import load_speexdsp
from minutes.adapters.transcribe_script import DEFAULT_TIMEOUT_S, Runner, run_in_group
from minutes.audio_prep.stage import prepare_audio
from minutes.ports.chunk_transcriber import ChunkTranscriber
from minutes.ports.echo_canceller import EchoCanceller
from minutes.ports.transcriber import TranscriptionError
from minutes.transcription.stage import transcribe_audio

SYSTEM_PYTHON = Path("/usr/bin/python3")  # what transcribe.sh runs the scripts with


class PortedPipeline:
    """Implements `minutes.ports.transcriber.Transcriber`."""

    def __init__(
        self,
        recognizer: ChunkTranscriber,
        scripts: Path,
        canceller: Callable[[], EchoCanceller | None] = load_speexdsp,
        python: Path = SYSTEM_PYTHON,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        run: Runner = run_in_group,  # injected so tests never start the scripts
        log: Callable[[str], None] = lambda _: None,
    ) -> None:
        self._recognizer = recognizer
        self._scripts = scripts
        self._canceller = canceller
        self._python = python
        self._timeout_s = timeout_s
        self._run = run
        self._log = log

    def transcribe(self, folder: Path, language: str) -> None:
        folder = folder.resolve()
        repo = LocalFolderRepository(folder.parent)
        try:
            prepare_audio(repo, folder.name, self._canceller(), self._log)
            transcribe_audio(repo, folder.name, self._recognizer, language, self._log)
        except (OSError, ValueError, EOFError, wave.Error) as e:
            # A WAV no reader can open, among others: reported per fixture, no traceback.
            raise TranscriptionError(f"{folder.name}: {e}") from e
        # Optional, as in transcribe.sh: if it breaks, the other side stays "Them".
        self._script("diarize.py", folder, required=False)
        self._script("merge.py", folder, required=True)

    def _script(self, name: str, folder: Path, *, required: bool) -> None:
        command = [str(self._python), "-I", str(self._scripts / name), str(folder)]
        try:
            result = self._run(command, env=_script_env(), timeout=self._timeout_s)
        except (OSError, subprocess.TimeoutExpired) as e:
            if required:
                raise TranscriptionError(f"{folder.name}: {name}: {e}") from e
            return
        if result.returncode != 0 and required:
            tail = "\n".join((result.stdout + result.stderr).strip().splitlines()[-5:])
            raise TranscriptionError(f"{folder.name}: {name} exited {result.returncode}: {tail}")


def _script_env() -> dict[str, str]:
    """transcribe.sh's environment: diarize.py looks for `speech` on PATH, which
    Homebrew and the installers put in folders the default PATH may lack."""
    extra = [os.path.expanduser(d) for d in EXTRA_PATH]
    return {**os.environ, "PATH": os.pathsep.join([*extra, os.environ.get("PATH", "")])}
