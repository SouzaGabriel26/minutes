import os
import time
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.summarize_script import SummarizeScript
from minutes.ports.summarizer import SummaryError


class FakeProcess:
    def __init__(self, cmd: list[str], write: str | None, code: int, out: str) -> None:
        folder = Path(cmd[-1])
        self.files = sorted(p.name for p in folder.iterdir())
        self.transcript = (folder / "transcript.md").read_text(encoding="utf-8")
        if write is not None:
            (folder / "summary.md").write_text(write, encoding="utf-8")
        self.returncode = code
        self.out = out
        self.pid = 0

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        return self.out, ""


def fake_popen(write: str | None, code: int = 0, out: str = "") -> Any:
    seen: dict[str, Any] = {}

    def popen(cmd: list[str], **kwargs: Any) -> FakeProcess:
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        seen["proc"] = FakeProcess(cmd, write, code, out)
        return seen["proc"]

    popen.seen = seen  # type: ignore[attr-defined]
    return popen


def test_runs_the_script_on_a_temporary_meeting_folder() -> None:
    popen = fake_popen("# Resumo\n")
    summary = SummarizeScript(Path("/repo/scripts/summarize.sh"), popen=popen).summarize(
        "# Transcript — x\n", "# Notes — x\n"
    )
    assert summary.markdown == "# Resumo\n"
    assert popen.seen["cmd"][:2] == ["bash", "/repo/scripts/summarize.sh"]
    assert popen.seen["kwargs"]["start_new_session"] is True
    assert popen.seen["proc"].files == ["notes.md", "transcript.md"]
    assert popen.seen["proc"].transcript == "# Transcript — x\n"


def test_notes_are_optional() -> None:
    popen = fake_popen("# Resumo\n")
    SummarizeScript(Path("s.sh"), popen=popen).summarize("t", None)
    assert popen.seen["proc"].files == ["transcript.md"]


def test_failure_reports_the_last_line() -> None:
    popen = fake_popen(None, code=1, out="STATUS Summarizing\nclaude CLI not found\n")
    with pytest.raises(SummaryError, match="claude CLI not found"):
        SummarizeScript(Path("s.sh"), popen=popen).summarize("t", None)


def test_empty_summary_is_an_error() -> None:
    with pytest.raises(SummaryError, match="empty"):
        SummarizeScript(Path("s.sh"), popen=fake_popen("  \n")).summarize("t", None)


def test_timeout_stops_the_whole_process_group(tmp_path: Path) -> None:
    # The script's child (standing in for `claude -p`) must die with it.
    pid_file = tmp_path / "child.pid"
    script = tmp_path / "slow.sh"
    script.write_text(f"sleep 30 &\necho $! > {pid_file}\nwait\n", encoding="utf-8")
    with pytest.raises(SummaryError, match="timed out"):
        SummarizeScript(script, timeout_s=0.5).summarize("t", None)
    child = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True
