"""`SpeechSynthesizer` backed by macOS `say`, which ships with every Mac: no
model download, no account, and the same voices on every machine with the same
macOS, so fixtures can be regenerated instead of committed.

`say -v '?'` lists voices one per line: `<name>  <locale>  # <sample sentence>`.
Names can contain spaces and parentheses (`Eddy (Portuguese (Brazil))`), so the
line is split on the locale column, not on whitespace.
"""

import re
import subprocess
import tempfile
import wave
from array import array
from collections.abc import Callable
from pathlib import Path

from minutes.ports.speech import SAMPLE_RATE, SpeechError, Voice

# A turn is a few sentences; `say` renders it faster than real time.
DEFAULT_TIMEOUT_S = 120

Runner = Callable[..., subprocess.CompletedProcess[str]]

_VOICE_LINE = re.compile(r"(?P<name>.+?)\s+(?P<locale>[a-z]{2,3}_[A-Za-z0-9]+)\s+#")


def parse_voices(listing: str) -> list[Voice]:
    voices = []
    for line in listing.splitlines():
        match = _VOICE_LINE.match(line)
        if match:
            voices.append(Voice(match["name"].strip(), match["locale"]))
    return voices


class MacOSSay:
    def __init__(
        self,
        executable: str = "say",
        timeout_s: float = DEFAULT_TIMEOUT_S,
        run: Runner = subprocess.run,  # injected so tests never start the real `say`
    ) -> None:
        self._executable = executable
        self._timeout_s = timeout_s
        self._run = run

    def voices(self) -> list[Voice]:
        return parse_voices(self._call(["-v", "?"]).stdout)

    def synthesize(self, text: str, voice: Voice) -> array:
        with tempfile.TemporaryDirectory(prefix="minutes-say-") as tmp:
            # Text goes through a file, so a turn starting with "-" is never read as a flag.
            source = Path(tmp) / "turn.txt"
            source.write_text(text, encoding="utf-8")
            out = Path(tmp) / "turn.wav"
            self._call(
                [
                    "-v",
                    voice.name,
                    "-f",
                    str(source),
                    "-o",
                    str(out),
                    "--file-format=WAVE",
                    f"--data-format=LEI16@{SAMPLE_RATE}",
                ]
            )
            return read_mono16(out)

    def _call(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        cmd = [self._executable, *args]
        try:
            done = self._run(
                cmd, capture_output=True, text=True, timeout=self._timeout_s, check=False
            )
        except FileNotFoundError:
            raise SpeechError(
                f"{self._executable!r} not found: rendering fixture audio needs macOS"
            ) from None
        except subprocess.TimeoutExpired:
            raise SpeechError(
                f"{self._executable} timed out after {self._timeout_s:.0f} s"
            ) from None
        if done.returncode != 0:
            detail = (done.stderr or done.stdout).strip() or f"exit code {done.returncode}"
            raise SpeechError(f"{self._executable} failed: {detail}")
        return done


def read_mono16(path: Path) -> array:
    try:
        with wave.open(str(path), "rb") as w:
            shape = (w.getnchannels(), w.getsampwidth(), w.getframerate())
            if shape != (1, 2, SAMPLE_RATE):
                raise SpeechError(
                    f"{path.name}: expected mono 16-bit {SAMPLE_RATE} Hz, got {shape}"
                )
            samples = array("h")
            samples.frombytes(w.readframes(w.getnframes()))
    except (OSError, wave.Error, EOFError) as e:
        raise SpeechError(f"cannot read {path.name}: {e}") from e
    return samples
