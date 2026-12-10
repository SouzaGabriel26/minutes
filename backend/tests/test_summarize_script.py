import subprocess
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.summarize_script import SummarizeScript
from minutes.ports.summarizer import SummaryError


def fake_run(write: str | None, code: int = 0, out: str = "") -> Any:
    seen: dict[str, Any] = {}

    def run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        folder = Path(cmd[-1])
        seen["cmd"] = cmd
        seen["files"] = sorted(p.name for p in folder.iterdir())
        seen["transcript"] = (folder / "transcript.md").read_text(encoding="utf-8")
        if write is not None:
            (folder / "summary.md").write_text(write, encoding="utf-8")
        return subprocess.CompletedProcess(cmd, code, out, "")

    run.seen = seen  # type: ignore[attr-defined]
    return run


def test_runs_the_script_on_a_temporary_meeting_folder() -> None:
    run = fake_run("# Resumo\n")
    summary = SummarizeScript(Path("/repo/scripts/summarize.sh"), run=run).summarize(
        "# Transcript — x\n", "# Notes — x\n"
    )
    assert summary.markdown == "# Resumo\n"
    assert run.seen["cmd"][:2] == ["bash", "/repo/scripts/summarize.sh"]
    assert run.seen["files"] == ["notes.md", "transcript.md"]
    assert run.seen["transcript"] == "# Transcript — x\n"


def test_notes_are_optional() -> None:
    run = fake_run("# Resumo\n")
    SummarizeScript(Path("s.sh"), run=run).summarize("t", None)
    assert run.seen["files"] == ["transcript.md"]


def test_failure_reports_the_last_line() -> None:
    run = fake_run(None, code=1, out="STATUS Summarizing\nclaude CLI not found\n")
    with pytest.raises(SummaryError, match="claude CLI not found"):
        SummarizeScript(Path("s.sh"), run=run).summarize("t", None)


def test_empty_summary_is_an_error() -> None:
    with pytest.raises(SummaryError, match="empty"):
        SummarizeScript(Path("s.sh"), run=fake_run("  \n")).summarize("t", None)
