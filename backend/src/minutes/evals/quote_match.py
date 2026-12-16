"""Matches the summary's action items to the ground truth by their quotes, in code.

Cheap, deterministic and free of LLM noise, so the summary eval gates on it (PRD 4,
#89); the LLM judge is reported next to it.

A summary item and a ground-truth item match by quote when their quotes share a run
of words (`match_by_quote`, owners ignored). The gate also asks for the right owner
(`match_by_quote_and_owner`): the owner as the reader sees it in summary.md must
name the ground-truth item's person ("Me" for the user). A task found by quote but
not by owner is usually given to the wrong person or to an unnamed
`Them (Speaker N)`.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from minutes.domain.summary import ActionItem, SpeakerIdentity
from minutes.evals.judge import SummaryItem
from minutes.summary.names import attendee_named
from minutes.summary.render import owner_text
from minutes.text import normalize

# How the summary names the user (the prompt asks for "Me"; transcripts say "You").
USER_OWNERS = frozenset({"me", "you"})

# Words two quotes must share in a row to be the same moment of the meeting. Fewer
# than four matches common phrases ("I'll do it"); a quote shorter than this must
# appear whole in the other.
MIN_SHARED_WORDS = 4


def quotes_overlap(a: str, b: str) -> bool:
    """The two quotes share MIN_SHARED_WORDS words in a row (after `normalize`), or
    the shorter one, if shorter than that, appears whole in the other."""
    x, y = normalize(a).split(), normalize(b).split()
    if not x or not y:
        return False
    need = min(MIN_SHARED_WORDS, len(x), len(y))
    runs = {tuple(x[i : i + need]) for i in range(len(x) - need + 1)}
    return any(tuple(y[i : i + need]) in runs for i in range(len(y) - need + 1))


def match_by_quote(
    items: Sequence[ActionItem], gold: Sequence[tuple[str, str]]
) -> tuple[SummaryItem, ...]:
    """`gold` is (id, quote) per ground-truth item. Each summary item, written as the
    judge's bullets are, with the ids of the gold items whose quote it shares."""
    return tuple(
        SummaryItem(
            _bullet(item),
            tuple(gid for gid, quote in gold if quotes_overlap(item.evidence.quote, quote)),
        )
        for item in items
    )


@dataclass(frozen=True, slots=True)
class GoldItem:
    id: str
    quote: str
    person: str  # the owner's name in the script
    is_user: bool  # the owner is the user ("You" in the script)
    # Everyone in the meeting: a first name two of them share names neither.
    people: tuple[str, ...] = ()


def owner_is(owner: str, gold: GoldItem) -> bool:
    """Whether `owner`, as summary.md shows it, names the gold item's person: the
    same full name, or a first name no one else in the meeting has
    (`attendee_named`), or "Me" for the user."""
    if gold.is_user and normalize(owner) in USER_OWNERS:
        return True
    return attendee_named(owner, gold.people or (gold.person,)) == gold.person


def match_by_quote_and_owner(
    items: Sequence[ActionItem],
    gold: Sequence[GoldItem],
    speakers: Mapping[str, SpeakerIdentity],
) -> tuple[SummaryItem, ...]:
    """Like `match_by_quote`, but a gold item also needs its owner. `speakers` maps
    transcript labels to the summary's identities, so a label is read as the name
    summary.md shows for it."""
    out = []
    for item in items:
        shown = owner_text(" ".join(item.owner.split()), dict(speakers))
        matches = tuple(
            g.id
            for g in gold
            if quotes_overlap(item.evidence.quote, g.quote) and owner_is(shown, g)
        )
        out.append(SummaryItem(_bullet(item, shown), matches))
    return tuple(out)


def _bullet(item: ActionItem, owner: str | None = None) -> str:
    due = f" ({item.due})" if item.due else ""
    return f"{owner or item.owner} — {item.task}{due}"
