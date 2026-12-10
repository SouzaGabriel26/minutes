import subprocess
import wave
from array import array
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.macos_say import MacOSSay, parse_voices
from minutes.ports.speech import SpeechError, Voice

LISTING = """\
Albert              en_US    # Hello! My name is Albert.
Eddy (English (US)) en_US    # Hello! My name is Eddy.
Eddy (Portuguese (Brazil)) pt_BR    # Olá! Meu nome é Eddy.
Luciana             pt_BR    # Olá, meu nome é Luciana.
Samantha            en_US    # Hello! My name is Samantha.
"""


def test_parse_voices_keeps_names_with_spaces() -> None:
    assert parse_voices(LISTING) == [
        Voice("Albert", "en_US"),
        Voice("Eddy (English (US))", "en_US"),
        Voice("Eddy (Portuguese (Brazil))", "pt_BR"),
        Voice("Luciana", "pt_BR"),
        Voice("Samantha", "en_US"),
    ]


class FakeRun:
    def __init__(self, returncode: int = 0, stdout: str = "", rate: int = 16_000) -> None:
        self.returncode, self.stdout, self.rate = returncode, stdout, rate
        self.calls: list[list[str]] = []
        self.texts: list[str] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        if "-o" in cmd and self.returncode == 0:
            self.texts.append(Path(cmd[cmd.index("-f") + 1]).read_text(encoding="utf-8"))
            with wave.open(cmd[cmd.index("-o") + 1], "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(self.rate)
                w.writeframes(array("h", [1, -2, 3]).tobytes())
        return subprocess.CompletedProcess(cmd, self.returncode, self.stdout, "voice not found")


def test_voices_runs_say_v_question_mark() -> None:
    run = FakeRun(stdout=LISTING)
    assert len(MacOSSay(run=run).voices()) == 5
    assert run.calls == [["say", "-v", "?"]]


def test_synthesize_asks_for_16k_mono_wav_and_reads_it() -> None:
    run = FakeRun()
    samples = MacOSSay(run=run).synthesize("-- não é um flag", Voice("Luciana", "pt_BR"))
    assert samples == array("h", [1, -2, 3])
    (cmd,) = run.calls
    assert cmd[:3] == ["say", "-v", "Luciana"]
    assert "--data-format=LEI16@16000" in cmd and "--file-format=WAVE" in cmd
    assert run.texts == ["-- não é um flag"]  # through a file, never argv


def test_failure_raises_with_stderr() -> None:
    with pytest.raises(SpeechError, match="voice not found"):
        MacOSSay(run=FakeRun(returncode=1)).synthesize("oi", Voice("Nope", "pt_BR"))


def test_wrong_format_raises() -> None:
    with pytest.raises(SpeechError, match="expected mono 16-bit"):
        MacOSSay(run=FakeRun(rate=22_050)).synthesize("oi", Voice("Luciana", "pt_BR"))


def test_missing_say_raises() -> None:
    def missing(*args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError

    with pytest.raises(SpeechError, match="needs macOS"):
        MacOSSay(run=missing).voices()
