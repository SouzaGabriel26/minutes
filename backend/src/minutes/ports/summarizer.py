"""Writes a meeting's summary from its transcript and notes.

Its implementation is `minutes summarize`'s `LLMSummarizer`; a Phase 2 summary
will be another one, so the summary eval compares them through this interface.
"""

from typing import Protocol

from minutes.domain.summary import Summary


class SummaryError(RuntimeError):
    """No summary came back (the CLI is missing, not signed in, or timed out)."""


class Summarizer(Protocol):
    def summarize(self, transcript_md: str, notes_md: str | None) -> Summary:
        """`transcript_md` and `notes_md` are the files' contents, as the app writes
        them. Raises `SummaryError` when no summary came back."""
        ...
