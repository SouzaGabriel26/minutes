"""The evals' result recorded on a Mac, for CI to check (#90).

`minutes eval --record` writes `evals/results/latest.json`: the run's results
file (`eval_report.py`) with, per eval, the fingerprint of the critical files it
measured (`critical.py`) and its verdict. Committed, it is what lets a pull
request into main that changed eval-critical code pass CI, which runs neither Whisper
(too slow without a Mac) nor `claude -p` (no API key): its git history is the
eval history (#92).
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, JsonValue

from minutes.fixtures.cli import REPO
from minutes.formats.timestamps import format_iso

SCHEMA_VERSION = 2  # 2: a verdict per eval
# Committed by `minutes eval --record`: the result CI checks, and the transcripts
# `minutes eval --no-transcription` reads.
RECORDED = REPO / "evals" / "results" / "latest.json"
RECORDED_TRANSCRIPTS = REPO / "evals" / "transcripts"


class RecordedJson(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: int
    # Of the last run, also for the evals it left out. Informational: the fingerprints and
    # the verdicts, one per eval, are what is checked.
    recorded_at: str
    commit: str  # HEAD when it ran
    fingerprints: dict[str, str]  # eval (a key of `critical.CRITICAL`) -> its fingerprint
    passed: dict[str, bool]  # eval -> whether its gated metrics passed
    results: JsonValue  # `eval_report.encode_results`, as a JSON object


def encode_recorded(
    recorded_at: datetime,
    commit: str,
    fingerprints: dict[str, str],
    passed: dict[str, bool],
    results: dict[str, JsonValue],
    before: RecordedJson | None = None,
) -> str:
    """`before` is the recorded result until now: the evals this run left out keep their
    fingerprint, their verdict and their numbers, so a change to the chat does not need an
    hour of transcription to be recorded, nor the other way round."""
    if before is not None and (kept := set(before.fingerprints) - set(fingerprints)):
        results = _merged(results, before.results, kept)
        fingerprints = {n: f for n, f in before.fingerprints.items() if n in kept} | fingerprints
        passed = {n: p for n, p in before.passed.items() if n in kept} | passed
        results["passed"] = all(passed.values())  # of the whole file, not only of this run
    model = RecordedJson(
        schema_version=SCHEMA_VERSION,
        recorded_at=format_iso(recorded_at),
        commit=commit,
        fingerprints=fingerprints,
        passed=passed,
        results=results,
    )
    return model.model_dump_json(indent=2) + "\n"


def _merged(new: dict[str, JsonValue], old: JsonValue, kept: set[str]) -> dict[str, JsonValue]:
    if not isinstance(old, dict):
        return new

    def rows(results: dict[str, JsonValue]) -> dict[str, JsonValue]:
        metrics = results.get("metrics")
        found = metrics if isinstance(metrics, list) else []
        return {str(m["id"]): m for m in found if isinstance(m, dict) and "id" in m}

    before = {i: m for i, m in rows(old).items() if i.split(".")[0] in kept}
    now = rows(new)
    out = {**new, **{name: old[name] for name in kept if name in old}}
    # In the new run's order, which is the thresholds file's.
    out["metrics"] = [before.get(i, m) for i, m in now.items()]
    return out


def decode_recorded(text: str) -> RecordedJson:
    """Raises ValueError for a file that is not a recorded result."""
    model = RecordedJson.model_validate_json(text)
    if model.schema_version != SCHEMA_VERSION:
        raise ValueError(f"unknown schema_version {model.schema_version}")
    return model


def problems(recorded: RecordedJson | None, name: str, fingerprint: str) -> list[str]:
    """Why the recorded result does not cover the code: empty when it does."""
    if recorded is None:
        return ["no recorded result (evals/results/latest.json)"]
    if name not in recorded.fingerprints:
        return [f"the {name} eval was never recorded"]
    found = []
    if recorded.fingerprints[name] != fingerprint:
        found.append(
            f"the recorded {name} result measured other code "
            f"(recorded {recorded.fingerprints[name][:12]}, now {fingerprint[:12]})"
        )
    if not recorded.passed.get(name, False):
        found.append(
            f"the recorded {name} eval ({recorded.recorded_at}) did not pass its thresholds"
        )
    return found
