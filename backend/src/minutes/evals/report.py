"""Text report of a summary eval run, with the change since the previous run."""

from minutes.evals.baseline_json import AGGREGATE, Scores
from minutes.evals.summary import KINDS, FixtureResult, Score, aggregate

_LABEL = {"decisions": "decisions", "action_items": "action items"}


def _metric(new: float | None, old: float | None, has_old: bool) -> str:
    text = "  -  " if new is None else f"{new:.2f}"
    if not has_old:
        return text
    if new is None or old is None:
        return f"{text} (was {'-' if old is None else f'{old:.2f}'})"
    delta = new - old
    return f"{text} ({'=' if abs(delta) < 0.005 else f'{delta:+.2f}'})"


def _line(name: str, kind: str, score: Score, old: Score | None) -> str:
    has_old = old is not None
    precision = _metric(score.precision, old.precision if old else None, has_old)
    recall = _metric(score.recall, old.recall if old else None, has_old)
    extra = score.items - score.matched_items
    return (
        f"{name:<16} {_LABEL[kind]:<13} P {precision:<14} R {recall:<14} "
        f"{score.found}/{score.gold} found, {extra} extra"
    )


def report_lines(results: list[FixtureResult], previous: Scores | None) -> list[str]:
    """One line per fixture and kind, then the aggregate. Each metric shows its
    change since `previous` (the last committed run) when there is one."""
    previous = previous or {}

    def old(name: str, kind: str) -> Score | None:
        return previous.get(name, {}).get(kind)

    lines = [
        _line(r.id, kind, r.kind(kind).score, old(r.id, kind)) for r in results for kind in KINDS
    ]
    lines.append("")
    lines += [_line("all", kind, aggregate(results, kind), old(AGGREGATE, kind)) for kind in KINDS]
    for r in results:
        for kind in KINDS:
            result = r.kind(kind)
            lines += [f"  {r.id} missed {_LABEL[kind][:-1]}: {m}" for m in result.missed]
            lines += [f"  {r.id} extra {_LABEL[kind][:-1]}: {e}" for e in result.extra]
    return lines
