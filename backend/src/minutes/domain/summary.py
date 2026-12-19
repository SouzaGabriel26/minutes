"""The summary of a meeting: the Markdown the app shows and, from Phase 2, the
structured items it is rendered from.

Every structured item points at the transcript line it comes from (`Evidence`),
so code can check that the summary did not invent it.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Evidence:
    """Where an item is said: the start of a transcript line and words copied from it."""

    at_ms: int
    quote: str

    def __post_init__(self) -> None:
        if self.at_ms < 0:
            raise ValueError(f"evidence time is negative: {self.at_ms}")
        if not self.quote.strip():
            raise ValueError("evidence quote is empty")


@dataclass(frozen=True, slots=True)
class Highlight:
    """What was said about one of the user's notes. `evidence` is None when the
    transcript does not cover the note."""

    note: str
    heading: str
    text: str
    evidence: Evidence | None


@dataclass(frozen=True, slots=True)
class Topic:
    """A topic the notes did not cover, with what was decided or left open."""

    text: str
    evidence: Evidence


@dataclass(frozen=True, slots=True)
class ActionItem:
    """A task someone committed to. `owner` is a name, a transcript label such as
    `Them (Speaker 2)`, or `Me` for the user; `due` is as said ("Friday")."""

    owner: str
    task: str
    due: str | None
    evidence: Evidence


@dataclass(frozen=True, slots=True)
class SpeakerIdentity:
    """Who a transcript label is, as far as the transcript shows: a name (someone
    addresses them, they introduce themselves) or at least a role ("design",
    "support"). `evidence` is the line that shows the name, None when there is none.
    `confidence` is the LLM's own: "high", "medium" or "low" (None in summaries
    written before it was asked)."""

    label: str
    name: str | None
    role: str | None
    evidence: Evidence | None
    confidence: str | None = None


@dataclass(frozen=True, slots=True)
class StructuredSummary:
    """The summary as data. `language` is the meeting's (ISO 639-1, e.g. "en", "pt"),
    which picks the section headings of the Markdown."""

    title: str
    language: str
    tldr: str
    highlights: tuple[Highlight, ...]
    other_topics: tuple[Topic, ...]
    action_items: tuple[ActionItem, ...]
    speakers: tuple[SpeakerIdentity, ...] = ()


@dataclass(frozen=True, slots=True)
class Summary:
    """`markdown` is summary.md. `structured` is what it was rendered from, None for
    a free-form summary (made before Phase 2, or read back from summary.md alone).
    `dropped` names the items whose quote was not found: topics and action items
    left out, and highlights kept without their evidence. `model` is the LLM that
    wrote it, when known."""

    markdown: str
    structured: StructuredSummary | None = None
    dropped: tuple[str, ...] = ()
    model: str | None = None
