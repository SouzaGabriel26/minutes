import json
import shutil
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from minutes.cli import app
from minutes.domain.script import MeetingScript
from minutes.domain.summary import Summary
from minutes.evals import all_cli
from minutes.evals import transcription_cli as transcription_eval
from minutes.evals.judge import Judgment
from minutes.evals.retrieval import FactResult, QuestionResult
from minutes.evals.retrieval_cli import RetrievalRun
from minutes.ports.llm import LLMError
from test_eval_answers import run_of
from test_eval_summary import (
    JUDGMENT,
    FakeJudge,
    FakeSummarizer,
    StructuredSummarizer,
    write_script,
)
from test_eval_transcription import PERFECT, FakeTranscriber, rendered

runner = CliRunner()

THRESHOLDS = """
[summary]
sources = ["ideal", "headset"]

[[metric]]
id = "transcription.all.wer"
max = 0.15

[[metric]]
id = "transcription.all.speaker_accuracy"
min = 0.75

[[metric]]
id = "summary.headset.quote_recall"
min = 0.80

[[metric]]
id = "summary.ideal.judge_precision"
gate = false
"""


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: MeetingScript) -> Path:
    """One rendered fixture in both variants, its script, thresholds, fake engines,
    and every output under tmp_path."""
    for variant in ("headset", "speakers"):
        rendered(tmp_path / "rendered" / variant / script.id, script)
    write_script(tmp_path / "scripts", script)
    (tmp_path / "thresholds.toml").write_text(THRESHOLDS, encoding="utf-8")
    (tmp_path / "baselines").mkdir()
    monkeypatch.setattr(transcription_eval, "_transcriber", lambda _: FakeTranscriber(PERFECT))
    monkeypatch.setattr(all_cli, "summarizer", lambda: StructuredSummarizer())
    monkeypatch.setattr(all_cli, "LLMJudge", lambda _: FakeJudge(JUDGMENT))
    monkeypatch.setattr(all_cli, "BASELINES", tmp_path / "baselines")
    monkeypatch.setattr(all_cli, "SCRIPTS", tmp_path / "scripts")
    # Search and the chat, measured: the first fact found, and one of two answers right.
    results = (QuestionResult("q", "decision", "en", (FactResult(1, 10), FactResult(11, 900))),)
    monkeypatch.setattr(all_cli, "measure_today", lambda _: RetrievalRun(results, ()))
    monkeypatch.setattr(all_cli, "run_answers", lambda *_, **__: run_of((True, False)))
    monkeypatch.setattr(all_cli, "load_retrieval_baseline", lambda: None)
    monkeypatch.setattr(all_cli, "load_baseline", lambda _: None)
    return tmp_path


def invoke(repo: Path, *args: str):
    return runner.invoke(
        app,
        [
            "eval",
            "--rendered",
            str(repo / "rendered"),
            "--thresholds",
            str(repo / "thresholds.toml"),
            "--report-dir",
            str(repo / "out"),
            "--runs",
            "1",
            *args,
        ],
    )


def test_a_clean_run_passes_and_writes_both_files(repo: Path) -> None:
    result = invoke(repo)
    assert result.exit_code == 0, result.output
    report = (repo / "out" / "report.md").read_text(encoding="utf-8")
    assert report in result.output
    assert "**PASS**: 3 of 3 gated metrics within their thresholds" in report
    assert "| `transcription.all.wer` | – | 0.0% |  |  | ≤ 15.0% | pass |" in report
    assert "| `summary.ideal.judge_precision` | – | 50.0% |  |  |  | report only |" in report
    # The judge's extra item is a failure of that case, listed under its source.
    assert "### Summary on ideal transcripts" in report
    assert "  - judge extra: Ana — contratar designer" in report

    results = json.loads((repo / "out" / "results.json").read_text(encoding="utf-8"))
    assert results["passed"] is True
    assert [m["id"] for m in results["metrics"]][0] == "transcription.all.wer"
    assert set(results["summary"]) == {"ideal", "headset"}
    assert results["summary"]["headset"]["transcripts"] == "fixtures/rendered/eval/headset"
    assert "all" in results["transcription"]["results"]
    assert (repo / "out" / "summaries" / "headset" / "sample-pt.md").exists()


def test_a_regression_against_the_baseline_exits_1(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert invoke(repo, "--no-summary").exit_code == 0
    last = repo / "rendered" / "eval" / transcription_eval.LAST_RUN_NAME
    (repo / "baselines" / "transcription.json").write_text(last.read_text(), encoding="utf-8")
    # A lost line: worse than the baseline beyond its tolerance.
    monkeypatch.setattr(transcription_eval, "_transcriber", lambda _: FakeTranscriber(PERFECT[:2]))
    result = invoke(repo, "--no-summary")
    assert result.exit_code == 1, result.output
    report = (repo / "out" / "report.md").read_text(encoding="utf-8")
    assert "**FAIL**" in report
    assert "- `transcription.all.wer`: " in report
    assert "worse than the baseline by" in report
    # The case behind it, with its baseline and the tolerance.
    assert "- **headset/sample-pt**" in report
    assert "  - worse: wer 0.0% → " in report
    # Skipped summary rows neither pass nor fail.
    assert "| `summary.headset.quote_recall` |  |  |  |  | ≥ 80.0% | skipped |" in report


class NoItems(StructuredSummarizer):
    """A structured summary that lost its action item."""

    def summarize(
        self, transcript_md: str, notes_md: str | None, attendees=(), named=None
    ) -> Summary:
        summary = super().summarize(transcript_md, notes_md, attendees, named)
        assert summary.structured is not None
        return replace(summary, structured=replace(summary.structured, action_items=()))


def test_a_summary_below_its_floor_fails(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(all_cli, "LLMJudge", lambda _: FakeJudge(Judgment(())))
    monkeypatch.setattr(all_cli, "summarizer", lambda: NoItems())
    result = invoke(repo)
    assert result.exit_code == 1
    assert "`summary.headset.quote_recall`: below the floor 80.0%" in result.output


def test_a_failed_summary_step_fails_the_run(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(all_cli, "summarizer", lambda: FakeSummarizer(fail=True))
    result = invoke(repo)
    assert result.exit_code == 1
    report = (repo / "out" / "report.md").read_text(encoding="utf-8")
    assert "summary on ideal: sample-pt: claude CLI not found" in report
    # Nothing was summarized, so the summary rows are skipped; the error fails the run.
    assert json.loads((repo / "out" / "results.json").read_text())["passed"] is False


def test_unreadable_thresholds_stop_before_running(repo: Path) -> None:
    (repo / "thresholds.toml").write_text("[[metric]]\nid = 'x'\n", encoding="utf-8")
    result = invoke(repo)
    assert result.exit_code == 1
    assert "invalid thresholds" in result.output
    assert not (repo / "out").exists()


def test_the_parts_still_run_alone(repo: Path) -> None:
    result = runner.invoke(
        app, ["eval", "transcription", "--rendered", str(repo / "rendered"), "--runs", "1"]
    )
    assert result.exit_code == 0, result.output
    assert not (repo / "out").exists()


def test_a_baseline_from_another_machine_does_not_gate_time(repo: Path) -> None:
    assert invoke(repo, "--no-summary").exit_code == 0
    last = repo / "rendered" / "eval" / transcription_eval.LAST_RUN_NAME
    data = json.loads(last.read_text())
    data["environment"]["chip"] = "another chip"
    (repo / "baselines" / "transcription.json").write_text(json.dumps(data), encoding="utf-8")
    (repo / "thresholds.toml").write_text(
        THRESHOLDS + '\n[[metric]]\nid = "transcription.all.seconds"\n', encoding="utf-8"
    )
    result = invoke(repo, "--no-summary")
    assert result.exit_code == 0, result.output
    assert "| `transcription.all.seconds` | – |" in result.output


def test_repeats_feed_the_quote_gate(repo: Path) -> None:
    result = invoke(repo, "--repeats", "2")
    assert result.exit_code == 0, result.output
    results = json.loads((repo / "out" / "results.json").read_text(encoding="utf-8"))
    assert len(results["summary"]["headset"]["quote_repeats"]) == 2
    recall = next(m for m in results["metrics"] if m["id"] == "summary.headset.quote_recall")
    assert recall["current"] == 1.0


def test_a_quoted_item_under_another_owner_is_a_gate_miss(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(all_cli, "summarizer", lambda: StructuredSummarizer("Ana Souza"))
    result = invoke(repo)
    assert result.exit_code == 1
    report = (repo / "out" / "report.md").read_text(encoding="utf-8")
    assert (
        "  - missed: Bruno Lima: Terminar os testes de pagamento "
        "(quoted, but under another owner)" in report
    )


# --- Recorded runs for CI (#90) ----------------------------------------------------

FINGERPRINT = "f" * 64
ALL = ("transcription", "summary", "retrieval", "answers")


@pytest.fixture
def recording(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The recorded result and transcripts under tmp_path, and git answering for a
    committed checkout."""
    from minutes.evals import ci_cli, critical

    monkeypatch.setattr(all_cli, "RECORDED", repo / "results" / "latest.json")
    monkeypatch.setattr(all_cli, "RECORDED_TRANSCRIPTS", repo / "transcripts")
    monkeypatch.setattr(ci_cli, "RECORDED", repo / "results" / "latest.json")
    monkeypatch.setattr(critical, "uncommitted", lambda _repo, _name: [])
    monkeypatch.setattr(critical, "fingerprint", lambda _repo, _name: FINGERPRINT)
    monkeypatch.setattr(critical, "head", lambda _repo: "abc123")
    # The defaults `--record` insists on, here the test's own folders.
    monkeypatch.setattr(all_cli, "DEFAULT_RENDER_DIR", repo / "rendered")
    monkeypatch.setattr(all_cli, "THRESHOLDS", repo / "thresholds.toml")
    monkeypatch.setattr(all_cli, "REPORT_DIR", repo / "out")
    return repo


def test_record_refuses_other_thresholds(recording: Path) -> None:
    loose = recording / "loose.toml"
    loose.write_text((recording / "thresholds.toml").read_text(encoding="utf-8"), encoding="utf-8")
    result = runner.invoke(
        app,
        ["eval", "--rendered", str(recording / "rendered"), "--thresholds", str(loose)]
        + ["--report-dir", str(recording / "out"), "--runs", "1", "--record"],
    )
    assert result.exit_code == 2
    assert not (recording / "results" / "latest.json").exists()


def test_a_summary_failure_does_not_fail_the_recorded_transcription() -> None:
    from minutes.evals.eval_report import EvalRun
    from minutes.evals.gate import Row
    from minutes.evals.thresholds import Threshold

    def row(id: str, status: str) -> Row:
        return Row(Threshold(id), None, 0.0, status, "")  # type: ignore[arg-type]

    def run(*rows: Row, errors: tuple[str, ...] = (), transcribed: bool = True) -> EvalRun:
        report = object() if transcribed else None
        return EvalRun(datetime.now(UTC), rows, report, {}, {}, errors)  # type: ignore[arg-type]

    ok = row("transcription.all.wer", "pass")
    assert all_cli.transcription_passed(
        run(ok, row("summary.headset.quote_recall", "fail"), errors=("summary on ideal: x",))
    )
    assert not all_cli.transcription_passed(run(ok, row("transcription.all.speaker", "fail")))
    assert not all_cli.transcription_passed(run(ok, transcribed=False))


def test_record_writes_the_result_and_the_transcripts(recording: Path) -> None:
    result = invoke(recording, "--record", "--repeats", "2")
    assert result.exit_code == 0, result.output
    assert "and transcripts/" in result.output
    recorded = json.loads((recording / "results" / "latest.json").read_text(encoding="utf-8"))
    assert recorded["fingerprints"] == dict.fromkeys(ALL, FINGERPRINT)
    assert recorded["commit"] == "abc123"
    assert recorded["passed"] == dict.fromkeys(ALL, True)
    assert recorded["results"]["passed"] is True
    # Only the sources the summary reads, and only what it reads.
    copied = sorted(
        str(p.relative_to(recording / "transcripts")) for p in recording.rglob("transcripts/**/*")
    )
    assert "headset/sample-pt/transcript.md" in copied
    assert not any(c.startswith("speakers") or c.endswith(".wav") for c in copied)

    for name in ALL:
        check = runner.invoke(app, ["eval", "check-recorded", "--eval", name])
        assert check.exit_code == 0, check.output
        assert f"recorded {name} run matches this code" in check.output


def test_record_refuses_uncommitted_critical_files(
    recording: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minutes.evals import critical

    monkeypatch.setattr(critical, "uncommitted", lambda _repo, _name: ["voices/stage.py"])
    result = invoke(recording, "--record", "--repeats", "2")
    assert result.exit_code == 1
    assert "commit or stash these first" in result.output
    assert not (recording / "rendered" / "eval").exists()  # refused before transcribing


def test_record_needs_both_evals_of_the_meetings_with_repeats(recording: Path) -> None:
    assert invoke(recording, "--record", "--repeats", "2", "--no-transcription").exit_code == 2
    assert invoke(recording, "--record", "--repeats", "2", "--no-summary").exit_code == 2
    assert invoke(recording, "--record").exit_code == 2  # one repeat
    assert not (recording / "results" / "latest.json").exists()


def test_record_refuses_code_that_changed_during_the_run(
    recording: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minutes.evals import critical

    calls = iter([FINGERPRINT] * 4 + ["0" * 64] + [FINGERPRINT] * 3)
    monkeypatch.setattr(critical, "fingerprint", lambda _repo, _name: next(calls))
    result = invoke(recording, "--record", "--repeats", "2")
    assert result.exit_code == 1
    assert "changed while the eval ran" in result.output
    assert not (recording / "results" / "latest.json").exists()


def test_without_transcription_the_summary_reads_the_recorded_transcripts(
    recording: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert invoke(recording, "--record", "--repeats", "2").exit_code == 0
    shutil.rmtree(recording / "rendered")  # no rendered audio needed

    def no_transcriber(_: object) -> None:
        raise AssertionError("--no-transcription must not transcribe")

    monkeypatch.setattr(transcription_eval, "_transcriber", no_transcriber)
    result = invoke(recording, "--no-transcription")
    assert result.exit_code == 0, result.output
    report = (recording / "out" / "report.md").read_text(encoding="utf-8")
    assert "| `transcription.all.wer` |  |  |  |  | ≤ 15.0% | skipped |" in report
    results = json.loads((recording / "out" / "results.json").read_text(encoding="utf-8"))
    assert results["transcription"] is None
    assert results["summary"]["headset"]["transcripts"] == "evals/transcripts/headset"


def test_check_recorded_fails_on_other_code_or_a_failed_run(
    recording: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minutes.evals import critical

    missing = runner.invoke(app, ["eval", "check-recorded", "--eval", "transcription"])
    assert missing.exit_code == 1
    assert "no recorded result" in missing.output
    assert "minutes eval --record" in missing.output

    assert invoke(recording, "--record", "--repeats", "2").exit_code == 0
    monkeypatch.setattr(critical, "fingerprint", lambda _repo, _name: "0" * 64)
    other = runner.invoke(app, ["eval", "check-recorded", "--eval", "summary"])
    assert other.exit_code == 1
    assert "measured other code" in other.output

    path = recording / "results" / "latest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["passed"]["summary"] = False
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(critical, "fingerprint", lambda _repo, _name: FINGERPRINT)
    failed_run = runner.invoke(app, ["eval", "check-recorded", "--eval", "summary"])
    assert failed_run.exit_code == 1
    assert "recorded summary eval" in failed_run.output
    assert "did not pass" in failed_run.output
    # Each eval has its own verdict: the transcription still passed.
    ok = runner.invoke(app, ["eval", "check-recorded", "--eval", "transcription"])
    assert ok.exit_code == 0, ok.output


def test_the_report_ends_with_the_name_confidence_when_names_were_scored(repo: Path) -> None:
    assert invoke(repo).exit_code == 0
    report = (repo / "out" / "report.md").read_text(encoding="utf-8")
    assert "## Speaker-name confidence" in report
    assert "scored names, Brier score" in report


def test_record_needs_every_committed_fixture_rendered_as_it_is(
    recording: Path, script: MeetingScript
) -> None:
    from minutes.evals.all_cli import rendering_problems

    scripts, rendered_dir = recording / "scripts", recording / "rendered"
    assert rendering_problems(scripts, rendered_dir) == []
    write_script(scripts, replace(script, id="other-pt"))
    shutil.rmtree(rendered_dir / "speakers" / script.id)
    changed = replace(script, title="Another title")
    shutil.rmtree(rendered_dir / "headset" / script.id)
    rendered(rendered_dir / "headset" / script.id, changed)
    assert rendering_problems(scripts, rendered_dir) == [
        "headset/other-pt: not rendered",
        f"headset/{script.id}: rendered from an older script.json",
        "speakers/other-pt: not rendered",
        f"speakers/{script.id}: not rendered",
    ]
    result = invoke(recording, "--record", "--repeats", "2")
    assert result.exit_code == 1
    assert "render them first" in result.output


# --- Search and the chat's answers (#126) ------------------------------------------

CHAT_THRESHOLDS = """
[[metric]]
id = "retrieval.all.recall_at_8"
min = 0.4

[[metric]]
id = "answers.all.correct"
min = 0.4

[[metric]]
id = "answers.all.tokens"
gate = false
"""
CHAT_ONLY = ("--no-transcription", "--no-summary")


def gate_the_chat(repo: Path) -> None:
    (repo / "thresholds.toml").write_text(THRESHOLDS + CHAT_THRESHOLDS, encoding="utf-8")


def test_search_and_the_answers_are_gated_and_reported(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate_the_chat(repo)
    result = invoke(repo, *CHAT_ONLY)
    assert result.exit_code == 0, result.output
    report = (repo / "out" / "report.md").read_text(encoding="utf-8")
    assert "**PASS**: 2 of 2 gated metrics" in report
    assert "| `answers.all.correct` | – | 50.0% |  |  | ≥ 40.0% | pass |" in report
    assert "| `answers.all.tokens` | – | 100 |  |  |  | report only |" in report
    assert "### Search\n\n- q #2: place 11" in report
    assert "### Answers\n\n- " in report
    results = json.loads((repo / "out" / "results.json").read_text(encoding="utf-8"))
    assert results["retrieval"]["score"]["facts"] == 2
    assert len(results["answers"]["answers"]) == 2

    monkeypatch.setattr(all_cli, "run_answers", lambda *_, **__: run_of((False, False)))
    failed_run = invoke(repo, *CHAT_ONLY)
    assert failed_run.exit_code == 1
    assert "`answers.all.correct`: below the floor 40.0%" in failed_run.output
    assert invoke(repo, *CHAT_ONLY, "--no-chat").exit_code == 2


def test_answers_that_stop_fail_the_run_and_keep_the_rest(
    recording: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def stop(*_: object, **__: object) -> None:
        raise LLMError("Claude Code's limit was reached")

    monkeypatch.setattr(all_cli, "run_answers", stop)
    result = invoke(recording, "--record", "--repeats", "2")
    assert result.exit_code == 1
    assert "- answers: Claude Code's limit was reached" in result.output
    path = recording / "results" / "latest.json"
    passed = json.loads(path.read_text(encoding="utf-8"))["passed"]
    assert passed == {**dict.fromkeys(ALL, True), "answers": False}


def test_one_pair_of_evals_is_recorded_next_to_the_other(
    recording: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minutes.evals import critical

    gate_the_chat(recording)
    path = recording / "results" / "latest.json"
    assert invoke(recording, "--record", "--repeats", "2").exit_code == 0
    before = json.loads(path.read_text(encoding="utf-8"))

    monkeypatch.setattr(critical, "fingerprint", lambda _repo, _name: "0" * 64)
    monkeypatch.setattr(all_cli, "run_answers", lambda *_, **__: run_of((True, True)))
    result = invoke(recording, "--record", *CHAT_ONLY)
    assert result.exit_code == 0, result.output
    after = json.loads(path.read_text(encoding="utf-8"))
    meetings, chat = ALL[:2], ALL[2:]
    assert after["fingerprints"] == {
        **dict.fromkeys(meetings, FINGERPRINT),
        **dict.fromkeys(chat, "0" * 64),
    }
    assert after["results"]["summary"] == before["results"]["summary"]
    assert after["results"]["passed"]
    now = {m["id"]: m for m in after["results"]["metrics"]}
    was = {m["id"]: m for m in before["results"]["metrics"]}
    assert list(now) == list(was)
    assert now["transcription.all.wer"] == was["transcription.all.wer"]
    assert now["transcription.all.wer"]["status"] == "pass"
    assert (was["answers.all.correct"]["current"], now["answers.all.correct"]["current"]) == (
        0.5,
        1.0,
    )

    # The file's verdict is the one of every eval in it.
    before["passed"]["summary"] = False
    path.write_text(json.dumps(before), encoding="utf-8")
    assert invoke(recording, "--record", *CHAT_ONLY).exit_code == 0
    assert not json.loads(path.read_text(encoding="utf-8"))["results"]["passed"]
