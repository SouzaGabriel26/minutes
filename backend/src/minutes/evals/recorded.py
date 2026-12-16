"""The evals' result recorded on a Mac, for CI to check (#90).

`minutes eval --record` writes `evals/results/latest.json`: the run's results
file (`eval_report.py`) with, per eval, the fingerprint of the critical files it
measured (`critical.py`) and its verdict. Committed, it is what lets a release
pull request that changed eval-critical code pass CI, which runs neither Whisper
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
    recorded_at: str
    commit: str  # HEAD when it ran; informational, the fingerprint is what is checked
    fingerprints: dict[str, str]  # eval ("transcription", "summary") -> `critical.fingerprint`
    passed: dict[str, bool]  # eval -> whether its gated metrics passed
    results: JsonValue  # `eval_report.encode_results`, as a JSON object


def encode_recorded(
    recorded_at: datetime,
    commit: str,
    fingerprints: dict[str, str],
    passed: dict[str, bool],
    results: JsonValue,
) -> str:
    model = RecordedJson(
        schema_version=SCHEMA_VERSION,
        recorded_at=format_iso(recorded_at),
        commit=commit,
        fingerprints=fingerprints,
        passed=passed,
        results=results,
    )
    return model.model_dump_json(indent=2) + "\n"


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
    found = []
    if recorded.fingerprints.get(name) != fingerprint:
        found.append(
            f"the recorded {name} result measured other code "
            f"(recorded {recorded.fingerprints.get(name, 'none')[:12]}, now {fingerprint[:12]})"
        )
    if not recorded.passed.get(name, False):
        found.append(
            f"the recorded {name} eval ({recorded.recorded_at}) did not pass its thresholds"
        )
    return found
