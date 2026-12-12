"""Text report of a summary eval run, with the change since the previous run."""

from minutes.evals.baseline_json import AGGREGATE, Scores
from minutes.evals.summary import FixtureResult, Score, aggregate


def _metric(new: float | None, old: float | None, has_old: bool) -> str:
    text = "  -  " if new is None else f"{new:.2f}"
    if not has_old:
        return text
    if new is None or old is None:
        return f"{text} (was {'-' if old is None else f'{old:.2f}'})"
    delta = new - old
    return f"{text} ({'=' if abs(delta) < 0.005 else f'{delta:+.2f}'})"


def _line(name: str, score: Score, old: Score | None) -> str:
    has_old = old is not None
    precision = _metric(score.precision, old.precision if old else None, has_old)
    recall = _metric(score.recall, old.recall if old else None, has_old)
    extra = score.items - score.matched_items
    return (
        f"{name:<16} action items  P {precision:<14} R {recall:<14} "
        f"{score.found}/{score.gold} found, {extra} extra"
    )


def fixture_lines(result: FixtureResult, previous: Scores | None) -> list[str]:
    """One fixture's line and its misses, without the aggregate (`minutes run`)."""
    lines = [_line(result.id, result.action_items.score, (previous or {}).get(result.id))]
    lines += [f"  missed action item: {m}" for m in result.action_items.missed]
    lines += [f"  extra action item: {e}" for e in result.action_items.extra]
    return lines


def report_lines(results: list[FixtureResult], previous: Scores | None) -> list[str]:
    """One line per fixture, then the aggregate. Each metric shows its change
    since `previous` (the last committed run) when there is one."""
    previous = previous or {}
    lines = [_line(r.id, r.action_items.score, previous.get(r.id)) for r in results]
    lines.append("")
    lines.append(_line("all", aggregate(results), previous.get(AGGREGATE)))
    for r in results:
        lines += [f"  {r.id} missed action item: {m}" for m in r.action_items.missed]
        lines += [f"  {r.id} extra action item: {e}" for e in r.action_items.extra]
    return lines
