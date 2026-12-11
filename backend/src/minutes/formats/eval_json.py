"""evals/baselines/transcription.json: the results of a transcription eval.

    {
      "schema_version": 1,
      "date": "2026-12-10",
      "transcriber": "scripts/transcribe.sh",
      "environment": {"machine": "...", "whisper_model": "..."},
      "results": {
        "<variant>/<case>" | "<variant>" | "all": {
          "mean": {metric: value}, "spread": {metric: value},
          "runs": [{metric: value}, ...]
        }
      }
    }

Only `runs` is read back; `mean` and `spread` are derived from it and written
so the file reads on its own in a diff or on GitHub.
"""

import json
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

from minutes.domain.evaluation import EvalReport, Metrics, Summary

SCHEMA_VERSION = 1
DIGITS = 4  # enough for a WER change of 0.01 percentage points


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _ResultJson(_Model):
    mean: dict[str, float]
    spread: dict[str, float]
    runs: list[dict[str, float]]


class _ReportJson(_Model):
    schema_version: Literal[1]
    date: date
    transcriber: str
    environment: dict[str, str]
    results: dict[str, _ResultJson]


def decode_report(text: str) -> EvalReport:
    # `date` is a string in JSON; strict mode would refuse it from Python input,
    # and model_validate_json parses it from JSON as intended.
    f = _ReportJson.model_validate_json(text)
    return EvalReport(
        f.date,
        f.transcriber,
        f.environment,
        {k: Summary(tuple(r.runs)) for k, r in f.results.items()},
    )


def encode_report(report: EvalReport) -> str:
    def rounded(m: Metrics) -> dict[str, float]:
        return {k: round(v, DIGITS) for k, v in m.items()}

    data = {
        "schema_version": SCHEMA_VERSION,
        "date": report.date.isoformat(),
        "transcriber": report.transcriber,
        "environment": report.environment,
        "results": {
            key: {
                "mean": rounded(s.mean),
                "spread": rounded(s.spread),
                "runs": [rounded(r) for r in s.runs],
            }
            for key, s in report.results.items()
        },
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
