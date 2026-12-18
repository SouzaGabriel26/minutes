"""`minutes eval history`: the recorded runs over time (#92).

Every `minutes eval --record` is committed as `evals/results/latest.json`, so the
file's git history is the eval history: no extra storage. This reads each
committed version and lays the gated metrics out with one column per run, oldest
first, so a trend or a step change shows at a glance.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass

from minutes.evals.recorded import RecordedJson, decode_recorded


@dataclass(frozen=True, slots=True)
class RecordedRun:
    commit: str  # the commit that added this version of the file
    recorded: RecordedJson


def table(runs: Sequence[RecordedRun]) -> list[str]:
    """Markdown: a header per run (date, commit, verdict), a row per metric that was
    gated in any run, in the order they first appear."""
    if not runs:
        return ["No recorded runs yet: `minutes eval --record` on a Mac, then commit."]
    columns = [_metrics(r.recorded) for r in runs]
    ids: list[str] = []
    for column in columns:
        ids += [i for i in column if i not in ids]
    header = ["metric"] + [
        f"{r.recorded.recorded_at[:10]} `{r.commit[:7]}` "
        + ("pass" if all(r.recorded.passed.values()) else "FAIL")
        for r in runs
    ]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for i in ids:
        cells = [_fmt(i, column.get(i)) for column in columns]
        lines.append(f"| `{i}` | " + " | ".join(cells) + " |")
    return lines


def _metrics(recorded: RecordedJson) -> dict[str, float | None]:
    results = recorded.results
    if not isinstance(results, dict) or not isinstance(results.get("metrics"), list):
        return {}
    out: dict[str, float | None] = {}
    for row in results["metrics"]:
        if isinstance(row, dict) and row.get("gated") and isinstance(row.get("id"), str):
            current = row.get("current")
            out[row["id"]] = float(current) if isinstance(current, int | float) else None
    return out


def _fmt(metric: str, value: float | None) -> str:
    if value is None:
        return "–"
    return f"{value:.2f}" if metric.endswith("realtime_factor") else f"{value:.1%}"


def decode_versions(versions: Sequence[tuple[str, str]]) -> tuple[list[RecordedRun], list[str]]:
    """(commit, file content) pairs -> the runs that decode, and why the rest did not."""
    runs, skipped = [], []
    for commit, text in versions:
        try:
            runs.append(RecordedRun(commit, decode_recorded(text)))
        except (ValueError, json.JSONDecodeError) as e:
            skipped.append(f"{commit[:7]}: {e}")
    return runs, skipped
