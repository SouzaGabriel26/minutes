from datetime import date

import pytest

from minutes.domain.evaluation import EvalReport, Summary
from minutes.formats.eval_json import decode_report, encode_report

REPORT = EvalReport(
    date(2026, 12, 10),
    "scripts/transcribe.sh",
    {"machine": "arm64", "whisper_model": "ggml-large-v3-turbo-q5_0.bin"},
    {"all": Summary(({"wer": 0.123456, "seconds": 10.0}, {"wer": 0.1, "seconds": 12.0}))},
)


def test_round_trip_keeps_the_runs_rounded() -> None:
    back = decode_report(encode_report(REPORT))
    assert back.date == REPORT.date and back.environment == REPORT.environment
    assert back.results["all"].runs == (
        {"wer": 0.1235, "seconds": 10.0},
        {"wer": 0.1, "seconds": 12.0},
    )


def test_writes_mean_and_spread_for_readers() -> None:
    text = encode_report(REPORT)
    assert '"mean": {\n        "wer": 0.1117' in text
    assert '"spread"' in text


def test_rejects_an_unknown_version() -> None:
    with pytest.raises(ValueError):
        decode_report(encode_report(REPORT).replace('"schema_version": 1', '"schema_version": 2'))
