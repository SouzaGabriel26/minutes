"""The summary `claude -p` writes for a meeting."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Summary:
    """Just Markdown for now; structured items (action items, decisions) come later."""

    markdown: str
