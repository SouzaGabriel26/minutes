"""Matches the summary's action items to the ground truth by their quotes, in code.

The LLM judge stays the official metric (Decision Log, #53). This one is cheap,
deterministic and the same on every run, so it is reported next to the judge's and
may replace it once they agree over several runs.

A summary item and a ground-truth item match when their quotes share a run of
words. Owners are not compared: a task found by quote that the judge rejects is
usually a task given to the wrong person (or to an unnamed `Them (Speaker N)`),
though the judge may also have rejected its wording.
"""

from collections.abc import Sequence

from minutes.domain.summary import ActionItem
from minutes.evals.judge import SummaryItem
from minutes.text import normalize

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


def _bullet(item: ActionItem) -> str:
    due = f" ({item.due})" if item.due else ""
    return f"{item.owner} — {item.task}{due}"
