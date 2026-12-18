import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from minutes.evals import critical, history
from minutes.evals.recorded import encode_recorded

PATH = "evals/results/latest.json"


def recorded(day: int, wer: float, passed: bool = True) -> str:
    results = {
        "metrics": [
            {"id": "transcription.all.wer", "gated": True, "current": wer},
            {"id": "summary.ideal.judge_recall", "gated": False, "current": 1.0},
        ]
    }
    when = datetime(2026, 12, day, 10, tzinfo=UTC)
    return encode_recorded(
        when, "c", {"transcription": "f" * 64}, {"transcription": passed}, results
    )


def commit(repo: Path, text: str) -> None:
    (repo / PATH).parent.mkdir(parents=True, exist_ok=True)
    (repo / PATH).write_text(text, encoding="utf-8")
    for args in (["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "r"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_the_git_history_of_the_recorded_file_is_the_eval_history(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    commit(tmp_path, recorded(14, 0.068))
    commit(tmp_path, recorded(15, 0.059))
    commit(tmp_path, recorded(16, 0.080, passed=False))
    commit(tmp_path, "{not json")

    versions = critical.file_versions(tmp_path, PATH, 3)
    assert len(versions) == 3  # the oldest run falls out
    runs, skipped = history.decode_versions(versions)
    assert [r.recorded.recorded_at[:10] for r in runs] == ["2026-12-15", "2026-12-16"]
    assert len(skipped) == 1

    lines = history.table(runs)
    assert lines[0].startswith("| metric | 2026-12-15 `")
    assert lines[0].endswith(" FAIL |")
    # Only gated metrics, one column per run, oldest first.
    assert lines[2] == "| `transcription.all.wer` | 5.9% | 8.0% |"
    assert len(lines) == 3


def test_no_runs_says_how_to_record_one() -> None:
    assert "minutes eval --record" in history.table([])[0]


def test_a_results_file_without_metrics_gives_an_empty_column() -> None:
    text = encode_recorded(datetime(2026, 12, 1, tzinfo=UTC), "c", {}, {}, {"other": 1})
    runs, _ = history.decode_versions([("a" * 40, text)])
    assert history.table(runs)[2:] == []
    assert json.loads(text)["results"] == {"other": 1}
