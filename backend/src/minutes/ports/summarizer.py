"""Writes a meeting's summary from its transcript and notes.

Its implementation is `minutes summarize`'s `LLMSummarizer` (one structured call
since Phase 2, step A); later steps are other implementations, so the summary eval
compares them through this interface.
"""

from collections.abc import Mapping, Sequence
from typing import Protocol

from minutes.domain.summary import Summary


class SummaryError(RuntimeError):
    """No summary came back (the CLI is missing, not signed in, or timed out)."""


class Summarizer(Protocol):
    def summarize(
        self,
        transcript_md: str,
        notes_md: str | None,
        attendees: Sequence[str] = (),
        named: Mapping[str, str] | None = None,
    ) -> Summary:
        """`transcript_md` and `notes_md` are the files' contents, as the app writes
        them. `attendees` is meta.json's list (the user first), `named` the labels the
        user already named (speakers.json). Raises `SummaryError` when no summary
        came back."""
        ...
