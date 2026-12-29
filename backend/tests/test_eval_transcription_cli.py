from pathlib import Path

import pytest
from typer.testing import CliRunner

from minutes.cli import app
from minutes.domain.script import MeetingScript
from minutes.evals import transcription_cli as eval_cli
from minutes.formats.eval_json import decode_report
from test_eval_transcription import PERFECT, FakeTranscriber, rendered

runner = CliRunner()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: MeetingScript) -> Path:
    """A rendered fixture in both variants, a fake transcriber, and every
    output redirected under tmp_path."""
    for variant in ("headset", "speakers"):
        rendered(tmp_path / "rendered" / variant / "sample-pt", script)
    monkeypatch.setattr(eval_cli, "_transcriber", lambda *_: FakeTranscriber(PERFECT))
    monkeypatch.setattr(eval_cli, "BASELINE", tmp_path / "baseline.json")
    return tmp_path


def invoke(repo: Path, *args: str):
    rendered = str(repo / "rendered")
    base = [
        "eval",
        "transcription",
        "--rendered",
        rendered,
        "--against",
        str(repo / "baseline.json"),
    ]
    return runner.invoke(app, [*base, *args])


def test_runs_every_fixture_and_saves_the_baseline(repo: Path) -> None:
    result = invoke(repo, "--runs", "2", "--save")
    assert result.exit_code == 0, result.output
    assert "No reference" in result.output
    assert "headset/sample-pt: WER 0.0%, speakers 100%" in result.output
    report = decode_report((repo / "baseline.json").read_text(encoding="utf-8"))
    assert list(report.results) == [
        "headset/sample-pt",
        "speakers/sample-pt",
        "all",
        "headset",
        "speakers",
    ]
    assert len(report.results["all"].runs) == 2
    assert (repo / "rendered" / "eval" / "transcription-last.json").exists()


def test_compares_with_the_baseline(repo: Path) -> None:
    assert invoke(repo, "--runs", "1", "--save").exit_code == 0
    result = invoke(repo, "--runs", "1", "--variant", "headset")
    assert result.exit_code == 0, result.output
    assert "Compared with baseline.json" in result.output
    assert "Worse" not in result.output


def test_a_missing_rendering_is_reported(repo: Path) -> None:
    result = invoke(repo, "other-case")
    assert result.exit_code == 1
    assert "minutes fixtures render" in result.output


def test_a_regression_fails_the_run(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert invoke(repo, "--runs", "1", "--save").exit_code == 0
    lost = FakeTranscriber(PERFECT[:2])
    monkeypatch.setattr(eval_cli, "_transcriber", lambda *_: lost)
    result = invoke(repo, "--runs", "1")
    assert result.exit_code == 1
    assert "all wer: 0.0% -> " in result.output


def test_a_subset_is_not_compared_with_full_aggregates(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert invoke(repo, "--runs", "1", "--save").exit_code == 0
    # Only the speakers variant, and worse: its own rows are flagged, but "all"
    # and "headset" add up other fixtures than the baseline's and are not compared.
    monkeypatch.setattr(eval_cli, "_transcriber", lambda *_: FakeTranscriber(PERFECT[:2]))
    result = invoke(repo, "--runs", "1", "--variant", "speakers")
    assert result.exit_code == 1
    assert "speakers wer" in result.output
    assert "all wer" not in result.output


def test_save_refuses_a_subset(repo: Path) -> None:
    result = invoke(repo, "--variant", "headset", "--save")
    assert result.exit_code == 2
    assert not (repo / "baseline.json").exists()


def test_an_os_update_is_still_the_same_machine() -> None:
    mac = {"machine": "arm64", "os": "macOS 27.0", "whisper_model": "m.bin", "chip": "M2"}
    assert eval_cli.same_machine(mac, {**mac, "os": "macOS 27.1"})
    assert not eval_cli.same_machine(mac, {**mac, "chip": "M4"})


def test_without_turns_steps_off_and_reports_without_failing(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert invoke(repo, "--runs", "1", "--save").exit_code == 0
    (repo / "rendered" / "eval" / "transcription-last.json").unlink()
    seen: list[list[eval_cli.Stage]] = []

    def ablated(without: list[eval_cli.Stage]) -> FakeTranscriber:
        seen.append(without)
        return FakeTranscriber(PERFECT[:2])

    monkeypatch.setattr(eval_cli, "_transcriber", ablated)
    result = invoke(repo, "--runs", "1", "--without", "voices", "--without", "echo")
    # Worse than the baseline, as a step is missing: reported, not a failure.
    assert result.exit_code == 0, result.output
    assert "Worse than the reference" in result.output
    assert seen == [[eval_cli.Stage.ECHO, eval_cli.Stage.VOICES]]
    work = repo / "rendered" / "eval"
    report = decode_report((work / "transcription-without-echo-voices.json").read_text("utf-8"))
    assert report.transcriber == "minutes transcribe without echo, voices"
    assert not (work / "transcription-last.json").exists()


def test_save_refuses_an_ablation(repo: Path) -> None:
    result = invoke(repo, "--without", "vad", "--save")
    assert result.exit_code == 2
    assert not (repo / "baseline.json").exists()


def test_a_wrong_attendee_list_is_reported_without_failing(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert invoke(repo, "--runs", "1", "--save").exit_code == 0
    monkeypatch.setattr(eval_cli, "_transcriber", lambda *_: FakeTranscriber(PERFECT[:2]))
    result = invoke(repo, "--runs", "1", "--attendees", "one-short")
    assert result.exit_code == 0, result.output
    work = repo / "rendered" / "eval"
    report = decode_report((work / "transcription-attendees-one-short.json").read_text("utf-8"))
    assert report.transcriber == "minutes transcribe attendees one-short"
    assert invoke(repo, "--attendees", "none", "--save").exit_code == 2


@pytest.mark.parametrize(("without", "checked"), [([], True), (["voice-check"], False)])
def test_the_voice_check_can_be_turned_off(without: list[str], checked: bool) -> None:
    pipeline = eval_cli._transcriber([eval_cli.Stage(s) for s in without])
    assert pipeline._check_voices is checked  # type: ignore[attr-defined]
