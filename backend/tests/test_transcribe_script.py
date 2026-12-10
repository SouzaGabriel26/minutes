import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.transcribe_script import TranscribeScript, run_in_group
from minutes.ports.transcriber import TranscriptionError


class FakeRun:
    def __init__(self, returncode: int = 0, output: str = "") -> None:
        self.returncode, self.output = returncode, output
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, self.returncode, self.output, "")


def test_keeps_the_audio_and_passes_an_absolute_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "m").mkdir()
    run = FakeRun()
    TranscribeScript(Path("/repo/scripts/transcribe.sh"), run=run).transcribe(Path("m"), "pt")
    cmd, kwargs = run.calls[0]
    assert cmd == ["/bin/bash", "/repo/scripts/transcribe.sh", str(tmp_path / "m"), "pt"]
    assert kwargs["env"]["MINUTES_KEEP_AUDIO"] == "1"


def test_a_failed_run_raises_with_its_last_lines(tmp_path: Path) -> None:
    run = FakeRun(1, "STATUS Removing speaker echo\nMissing whisper-cli — run setup.sh\n")
    with pytest.raises(TranscriptionError, match="Missing whisper-cli"):
        TranscribeScript(Path("t.sh"), run=run).transcribe(tmp_path, "auto")


def test_a_hung_run_raises(tmp_path: Path) -> None:
    def hang(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd, 5)

    with pytest.raises(TranscriptionError, match="no transcript after 5 s"):
        TranscribeScript(Path("t.sh"), run=hang).transcribe(tmp_path, "en")


def test_a_timeout_kills_the_children_too(tmp_path: Path) -> None:
    marker = tmp_path / "late"
    # The child outlives bash unless the whole group is killed.
    script = f"(sleep 1; touch {marker}) & wait"
    with pytest.raises(subprocess.TimeoutExpired):
        run_in_group(["/bin/bash", "-c", script], env={}, timeout=0.2)
    time.sleep(1.5)
    assert not marker.exists()
