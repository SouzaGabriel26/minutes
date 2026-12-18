"""Text report of a summary eval run, with the change since the previous run."""

from minutes.evals.baseline_json import AGGREGATE, Scores
from minutes.evals.names import NameScore
from minutes.evals.summary import (
    FixtureResult,
    Score,
    aggregate,
    aggregate_names,
    aggregate_quotes,
)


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


def _quote_line(score: Score, dropped: int | None, label: str = "by quote") -> str:
    """A code-only match of a structured summary, under the judge's line."""
    precision = "  -  " if score.precision is None else f"{score.precision:.2f}"
    recall = "  -  " if score.recall is None else f"{score.recall:.2f}"
    tail = "" if dropped is None else f", {dropped} failed the quote check"
    found = f"{score.found}/{score.gold} found{tail}"
    return f"{'':<16} {label:<13} P {precision:<14} R {recall:<14} {found}"


def _quote_lines(result: FixtureResult) -> list[str]:
    if result.quotes is None:
        return []
    return [
        _quote_line(result.quotes.match.score, result.quotes.dropped),
        _quote_line(result.quotes.owned.score, None, "+ owner"),
    ]


def _names_line(score: NameScore) -> str:
    accuracy = "  -  " if score.accuracy is None else f"{score.accuracy:.2f}"
    precision = "  -  " if score.precision is None else f"{score.precision:.2f}"
    return (
        f"{'':<16} speaker names accuracy {accuracy} precision {precision}  "
        f"{score.right}/{score.labels} labels named right, {score.shown} shown"
    )


def _name_details(result: FixtureResult, prefix: str) -> list[str]:
    return [
        f"  {prefix}{n.label}: {n.name or 'unnamed'} (score {n.score}, "
        f"{'shown' if n.shown else 'hidden'}), is {n.person or 'unknown'}"
        for n in result.named
        if n.name is not None and not n.right
    ]


def _quote_details(result: FixtureResult, prefix: str) -> list[str]:
    if result.quotes is None:
        return []
    return [f"  {prefix}found by quote, wrong owner: {m}" for m in result.quotes.owner_misses]


def fixture_lines(result: FixtureResult, previous: Scores | None) -> list[str]:
    """One fixture's line and its misses, without the aggregate (`minutes run`)."""
    lines = [_line(result.id, result.action_items.score, (previous or {}).get(result.id))]
    lines += _quote_lines(result)
    lines += [f"  missed action item: {m}" for m in result.action_items.missed]
    lines += [f"  extra action item: {e}" for e in result.action_items.extra]
    lines += _quote_details(result, "")
    if result.names is not None:
        lines.append(_names_line(result.names))
        lines += _name_details(result, "wrong name ")
    return lines


def report_lines(results: list[FixtureResult], previous: Scores | None) -> list[str]:
    """One line per fixture, then the aggregate. Each metric shows its change
    since `previous` (the last committed run) when there is one."""
    previous = previous or {}
    lines: list[str] = []
    for r in results:
        lines.append(_line(r.id, r.action_items.score, previous.get(r.id)))
        lines += _quote_lines(r)
    lines.append("")
    lines.append(_line("all", aggregate(results), previous.get(AGGREGATE)))
    quotes = aggregate_quotes(results)
    if quotes is not None:
        dropped = sum(r.quotes.dropped for r in results if r.quotes is not None)
        lines.append(_quote_line(quotes, dropped))
        owned = aggregate_quotes(results, owned=True)
        if owned is not None:
            lines.append(_quote_line(owned, None, "+ owner"))
    names = aggregate_names(results)
    if names is not None:
        lines.append(_names_line(names))
    for r in results:
        lines += [f"  {r.id} missed action item: {m}" for m in r.action_items.missed]
        lines += [f"  {r.id} extra action item: {e}" for e in r.action_items.extra]
        lines += _quote_details(r, f"{r.id} ")
        lines += _name_details(r, f"{r.id} wrong name ")
    return lines
