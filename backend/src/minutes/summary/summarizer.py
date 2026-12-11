"""Writes a meeting's summary with one LLM call, as `scripts/summarize.sh` does.

The prompt is `scripts/summary-prompt.md`, unchanged, sent as the system prompt;
the meeting (notes, then transcript) is the user message, in the same order and
with the same blank line between them as the script's pipe.
"""

from collections.abc import Callable

from minutes.domain.summary import Summary
from minutes.formats.notes_md import encode_notes
from minutes.formats.transcript_md import encode_transcript
from minutes.ports.llm import LLMError, LLMProvider, LLMRequest
from minutes.ports.repository import MeetingId, MeetingRepository
from minutes.ports.summarizer import Summarizer, SummaryError

NO_TRANSCRIPT = "No transcript.md yet — transcribe first"


def summary_input(transcript_md: str, notes_md: str | None) -> str:
    """What summarize.sh pipes into `claude -p`: notes.md, a newline, transcript.md."""
    return f"{notes_md or ''}\n{transcript_md}"


class LLMSummarizer:
    """Implements `minutes.ports.summarizer.Summarizer` over any `LLMProvider`."""

    def __init__(self, llm: LLMProvider, prompt: str) -> None:
        self._llm = llm
        self._prompt = prompt

    def summarize(self, transcript_md: str, notes_md: str | None) -> Summary:
        request = LLMRequest(
            prompt=summary_input(transcript_md, notes_md), system=self._prompt, purpose="summary"
        )
        try:
            markdown = self._llm.complete(request).text
        except LLMError as e:
            raise SummaryError(str(e)) from e
        if not markdown.strip():
            raise SummaryError("the summary came back empty")
        # `claude -p > summary.md` ends the file with a newline; keep that.
        return Summary(markdown if markdown.endswith("\n") else markdown + "\n")


def summarize_meeting(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    summarizer: Summarizer,
    status: Callable[[str], None],
) -> Summary:
    """Summarizes a stored meeting and saves summary.md (atomically, through the
    repository). `status` gets the progress labels the app shows.

    Raises `SummaryError` when there is no transcript or no summary came back, and
    whatever `repo.load` raises for a missing or malformed meeting."""
    stored = repo.load(meeting_id)
    if stored.transcript is None:
        raise SummaryError(NO_TRANSCRIPT)
    meeting = stored.meeting
    transcript_md = encode_transcript(meeting.title, meeting.started_at, list(stored.transcript))
    notes_md = None if stored.notes is None else encode_notes(meeting.title, list(stored.notes))
    status("Summarizing with Claude")
    summary = summarizer.summarize(transcript_md, notes_md)
    repo.save_summary(meeting_id, summary)
    status("Done")
    return summary
