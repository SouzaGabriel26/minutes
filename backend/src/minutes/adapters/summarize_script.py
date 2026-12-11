"""`Summarizer` that runs today's `scripts/summarize.sh`, unchanged, on a
temporary meeting folder. Measuring the script itself (not a re-implementation of
its prompt) is what makes the summary eval a baseline for Phase 2.
"""

import os
import signal
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from minutes.domain.summary import Summary
from minutes.ports.summarizer import SummaryError

# A summary takes a minute or two; past this, something is stuck.
DEFAULT_TIMEOUT_S = 600

Popen = Callable[..., subprocess.Popen[str]]


class SummarizeScript:
    def __init__(
        self,
        script: Path,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        popen: Popen = subprocess.Popen,  # injected so tests never start the real CLI
    ) -> None:
        self._script = script
        self._timeout_s = timeout_s
        self._popen = popen

    def summarize(self, transcript_md: str, notes_md: str | None) -> Summary:
        # A folder outside the repo, so `claude -p` (run from inside it by the
        # script) does not load the repo's CLAUDE.md into the summary's context.
        with tempfile.TemporaryDirectory(prefix="minutes-summary-") as tmp:
            folder = Path(tmp)
            (folder / "transcript.md").write_text(transcript_md, encoding="utf-8")
            if notes_md is not None:
                (folder / "notes.md").write_text(notes_md, encoding="utf-8")
            # Its own process group, so a timeout stops `claude -p` too, not only bash
            # (the same way the app cancels a job).
            proc = self._popen(
                ["bash", str(self._script), str(folder)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            try:
                stdout, stderr = proc.communicate(timeout=self._timeout_s)
            except subprocess.TimeoutExpired as e:
                os.killpg(proc.pid, signal.SIGTERM)
                proc.communicate()
                raise SummaryError(f"summarize.sh timed out after {self._timeout_s:.0f} s") from e
            summary = folder / "summary.md"
            if proc.returncode != 0 or not summary.exists():
                lines = [ln for ln in (stdout + stderr).splitlines() if ln.strip()]
                detail = lines[-1].strip() if lines else f"exit code {proc.returncode}"
                raise SummaryError(f"summarize.sh failed: {detail}")
            markdown = summary.read_text(encoding="utf-8")
        if not markdown.strip():
            raise SummaryError("summarize.sh wrote an empty summary")
        return Summary(markdown)
