"""`minutes run`: one fixture through fake engines, scored and compared with
baselines written under tmp_path."""

import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from minutes.cli import app
from minutes.domain.evaluation import EvalReport, Summary
from minutes.domain.script import MeetingScript
from minutes.evals import run_cli
from minutes.evals.run_cli import run_and_report
from minutes.evals.transcription_cli import machine_environment
from minutes.formats.eval_json import encode_report
from minutes.formats.script_json import encode_script
from test_eval_summary import JUDGMENT, FakeJudge, FakeSummarizer
from test_eval_transcription import PERFECT, FakeTranscriber, rendered

runner = CliRunner()
KEY = "headset/sample-pt"


def baseline(path: Path, wer: float, seconds: float = 1.0, here: bool = False) -> Path:
    metrics = {
        "wer": wer,
        "wer_you": wer,
        "wer_them": wer,
        "speaker_accuracy": 1.0,
        "side_accuracy": 1.0,
        "seconds": seconds,
        "realtime_factor": seconds / 13,
    }
    environment = machine_environment() if here else {}
    report = EvalReport(
        date(2026, 12, 1), "scripts/transcribe.sh", environment, {KEY: Summary((metrics,))}
    )
    path.write_text(encode_report(report), encoding="utf-8")
    return path


def test_transcribes_summarizes_and_scores_a_copy(
    tmp_path: Path, script: MeetingScript, capsys: pytest.CaptureFixture[str]
) -> None:
    source = rendered(tmp_path / "rendered" / "headset" / "sample-pt", script)
    work = tmp_path / "work"
    summarizer = FakeSummarizer()
    worse = run_and_report(
        FakeTranscriber(PERFECT),
        (summarizer, FakeJudge(JUDGMENT)),
        KEY,
        source,
        work,
        baseline(tmp_path / "transcription.json", 0.0),
        tmp_path / "no-summary-baseline.json",
    )
    out = capsys.readouterr().out
    assert not worse
    assert "Compared with transcription.json" in out
    assert KEY in out and "0.0%" in out
    assert "sample-pt        action items  P 0.50" in out
    assert "  extra action item: Ana — contratar designer" in out
    # The summarizer read the run's own transcript, and both outputs stay to inspect.
    assert summarizer.inputs[0][0] == (work / "transcript.md").read_text(encoding="utf-8")
    assert (work / "summary.md").exists()
    assert not (source / "transcript.md").exists()


def test_a_worse_transcript_is_reported(
    tmp_path: Path, script: MeetingScript, capsys: pytest.CaptureFixture[str]
) -> None:
    source = rendered(tmp_path / "src", script)
    worse = run_and_report(
        FakeTranscriber(PERFECT[:2]),
        None,
        KEY,
        source,
        tmp_path / "work",
        baseline(tmp_path / "transcription.json", 0.0),
    )
    assert worse
    out = capsys.readouterr().out
    assert f"{KEY} wer: 0.0% -> " in out
    assert "action items" not in out  # --no-summary


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: MeetingScript) -> Path:
    """A fixture script under tmp_path, which stands in for the repository root."""
    meetings = tmp_path / "fixtures" / "meetings" / "sample-pt"
    meetings.mkdir(parents=True)
    (meetings / "script.json").write_text(encode_script(script), encoding="utf-8")
    monkeypatch.setattr(run_cli, "REPO", tmp_path)
    return tmp_path


def test_renders_a_missing_fixture_then_runs_it(
    repo: Path, monkeypatch: pytest.MonkeyPatch, script: MeetingScript
) -> None:
    renders: list[tuple[Any, ...]] = []
    runs: list[tuple[Any, ...]] = []

    def fake_render(
        synth: object, cases: list[str], scripts: Path, out: Path, variants: list
    ) -> None:
        renders.append((cases, scripts, out, variants))
        rendered(out / variants[0] / cases[0], script)

    def fake_run(transcriber: object, summary: object, key: str, source: Path, work: Path) -> bool:
        runs.append((summary, key, source, work))
        return False

    monkeypatch.setattr(run_cli, "run_render", fake_render)
    monkeypatch.setattr(run_cli, "run_and_report", fake_run)
    rendered_dir = repo / "rendered"
    args = ["run", "fixtures/meetings/sample-pt", "--rendered", str(rendered_dir)]
    result = runner.invoke(app, [*args, "--variant", "speakers", "--no-summary"])
    assert result.exit_code == 0, result.output
    assert renders == [(["sample-pt"], repo / "fixtures" / "meetings", rendered_dir, ["speakers"])]
    assert runs == [
        (
            None,
            "speakers/sample-pt",
            rendered_dir / "speakers" / "sample-pt",
            rendered_dir / "run" / "speakers" / "sample-pt",
        )
    ]

    # Rendered now: a second run (by bare id) skips the render.
    assert (
        runner.invoke(
            app,
            [
                "run",
                "sample-pt",
                "--rendered",
                str(rendered_dir),
                "--variant",
                "speakers",
                "--no-summary",
            ],
        ).exit_code
        == 0
    )
    assert len(renders) == 1


def test_a_regression_exits_1(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_cli, "run_render", lambda *a: None)
    monkeypatch.setattr(run_cli, "run_and_report", lambda *a: True)
    args = ["run", "sample-pt", "--no-summary", "--rendered", str(repo / "rendered")]
    assert runner.invoke(app, args).exit_code == 1


def test_a_failed_summary_still_reports_the_transcript(
    tmp_path: Path, script: MeetingScript, capsys: pytest.CaptureFixture[str]
) -> None:
    source = rendered(tmp_path / "src", script)
    failed = run_and_report(
        FakeTranscriber(PERFECT),
        (FakeSummarizer(fail=True), FakeJudge(JUDGMENT)),
        KEY,
        source,
        tmp_path / "work",
        baseline(tmp_path / "transcription.json", 0.0),
    )
    captured = capsys.readouterr()
    assert failed
    assert "Compared with transcription.json" in captured.out
    assert f"{KEY}: summary failed: claude CLI not found" in captured.err


def test_time_alone_does_not_fail_a_run(tmp_path: Path, script: MeetingScript) -> None:
    source = rendered(tmp_path / "src", script)
    # Measured on this machine, impossibly fast: any real run is slower beyond tolerance.
    fast = baseline(tmp_path / "transcription.json", 0.0, seconds=-100.0, here=True)
    worse = run_and_report(FakeTranscriber(PERFECT), None, KEY, source, tmp_path / "work", fast)
    assert not worse


def test_an_unknown_fixture_is_refused(repo: Path) -> None:
    result = runner.invoke(app, ["run", "fixtures/meetings/nope"])
    assert result.exit_code == 2
    # Typer prints the error in a box sized to the terminal, colored on CI: a long
    # temp path (macOS) wraps the message across box lines.
    plain = re.sub(r"\x1b\[[0-9;]*m|[│╭╮╰╯─]", " ", result.output)
    assert "has no script.json" in " ".join(plain.split())
