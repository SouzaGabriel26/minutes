import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from minutes.cli import app
from minutes.domain.script import MeetingScript
from minutes.domain.summary import Summary
from minutes.evals import cli as eval_cli
from minutes.evals.baseline_json import AGGREGATE, decode_scores, encode_run
from minutes.evals.cli import run_summary_eval
from minutes.evals.judge import Judgment, SummaryItem
from minutes.evals.report import report_lines
from minutes.evals.summary import Run, Score, aggregate, evaluate, score_kind
from minutes.formats.script_json import encode_script
from minutes.ports.summarizer import SummaryError


class FakeSummarizer:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.inputs: list[tuple[str, str | None]] = []

    def summarize(self, transcript_md: str, notes_md: str | None) -> Summary:
        self.inputs.append((transcript_md, notes_md))
        if self.fail:
            raise SummaryError("claude CLI not found")
        return Summary("# Resumo\n\n## Ações\n- [ ] Bruno — testes de pagamento\n")


class FakeJudge:
    def __init__(self, judgment: Judgment) -> None:
        self.judgment = judgment

    def judge(self, script: MeetingScript, summary: str) -> Judgment:
        return self.judgment


JUDGMENT = Judgment(
    action_items=(
        SummaryItem("Bruno — testes de pagamento", ("A1",)),
        SummaryItem("Ana — contratar designer", ()),
    ),
    judge_model="judge-model",
)


def test_score_kind_counts_both_sides() -> None:
    items = (SummaryItem("a", ("G1", "G2")), SummaryItem("b", ("G1",)), SummaryItem("c", ()))
    result = score_kind(items, [("G1", "one"), ("G2", "two"), ("G3", "three")])
    assert result.score == Score(gold=3, items=3, matched_items=2, found=2)
    assert result.score.precision == pytest.approx(2 / 3)
    assert result.score.recall == pytest.approx(2 / 3)
    assert result.missed == ("three",)
    assert result.extra == ("c",)


def test_empty_sides_have_no_ratio() -> None:
    assert Score(0, 0, 0, 0).precision is None
    assert Score(0, 0, 0, 0).recall is None


def test_evaluate_uses_ideal_transcript_and_names_owners(script: MeetingScript) -> None:
    summarizer = FakeSummarizer()
    result = evaluate(script, summarizer, FakeJudge(JUDGMENT))
    assert summarizer.inputs[0][0].startswith("# Transcript — Sync de lançamento")
    assert result.action_items.score == Score(gold=1, items=2, matched_items=1, found=1)
    assert result.action_items.extra == ("Ana — contratar designer",)
    assert result.judge_model == "judge-model"


def test_missed_items_name_their_owner(script: MeetingScript) -> None:
    result = evaluate(script, FakeSummarizer(), FakeJudge(Judgment(action_items=())))
    assert result.action_items.missed == ("Bruno Lima: Terminar os testes de pagamento",)


def test_aggregate_is_a_micro_average(script: MeetingScript) -> None:
    one = evaluate(script, FakeSummarizer(), FakeJudge(JUDGMENT))
    total = aggregate([one, one])
    assert total == Score(gold=2, items=4, matched_items=2, found=2)
    assert total.precision == 0.5


def test_baseline_round_trips_the_counts(script: MeetingScript) -> None:
    result = evaluate(script, FakeSummarizer(), FakeJudge(JUDGMENT))
    run = Run(datetime(2026, 12, 10, 12, tzinfo=UTC), "ideal", "judge-model", (result,))
    text = encode_run(run)
    data = json.loads(text)
    assert data["created_at"] == "2026-12-10T12:00:00Z"
    assert data["schema_version"] == 2
    assert data["fixtures"][0]["action_items"]["precision"] == 0.5
    assert data["aggregate"]["action_items"]["recall"] == 1.0
    assert "decisions" not in data["fixtures"][0]
    scores = decode_scores(text)
    assert scores["sample-pt"] == result.action_items.score
    assert scores[AGGREGATE] == Score(gold=1, items=2, matched_items=1, found=1)


def test_an_older_baseline_says_why_it_cannot_be_read() -> None:
    with pytest.raises(ValueError, match="unsupported schema_version 1"):
        decode_scores(json.dumps({"schema_version": 1, "decisions": {}}))


def test_report_shows_the_change_since_the_previous_run(script: MeetingScript) -> None:
    result = evaluate(script, FakeSummarizer(), FakeJudge(JUDGMENT))
    previous = {"sample-pt": Score(1, 1, 1, 1)}
    lines = report_lines([result], previous)
    line = next(ln for ln in lines if ln.startswith("sample-pt"))
    assert "P 0.50 (-0.50)" in line
    assert "R 1.00 (=)" in line
    assert "  sample-pt extra action item: Ana — contratar designer" in lines
    assert any(ln.startswith("all ") for ln in lines)


def write_script(folder: Path, script: MeetingScript) -> None:
    (folder / script.id).mkdir(parents=True)
    (folder / script.id / "script.json").write_text(encode_script(script), encoding="utf-8")


def test_full_run_writes_the_baseline(tmp_path: Path, script: MeetingScript) -> None:
    write_script(tmp_path / "scripts", script)
    out = tmp_path / "baselines" / "summary.json"
    run_summary_eval(
        FakeSummarizer(),
        FakeJudge(JUDGMENT),
        None,
        tmp_path / "scripts",
        None,
        out,
        save=True,
        summaries_dir=tmp_path / "runs",
    )
    assert json.loads(out.read_text())["transcripts"] == "ideal"
    assert (tmp_path / "runs" / "sample-pt.md").read_text().startswith("# Resumo")


def test_subset_or_failure_leaves_the_baseline(tmp_path: Path, script: MeetingScript) -> None:
    write_script(tmp_path / "scripts", script)
    out = tmp_path / "summary.json"
    run_summary_eval(
        FakeSummarizer(),
        FakeJudge(JUDGMENT),
        ["sample-pt"],
        tmp_path / "scripts",
        None,
        out,
        save=True,
        summaries_dir=None,
    )
    assert not out.exists()
    with pytest.raises(typer.Exit):
        run_summary_eval(
            FakeSummarizer(fail=True),
            FakeJudge(JUDGMENT),
            None,
            tmp_path / "scripts",
            None,
            out,
            save=True,
            summaries_dir=None,
        )
    assert not out.exists()


def test_transcripts_are_read_from_a_folder(tmp_path: Path, script: MeetingScript) -> None:
    write_script(tmp_path / "scripts", script)
    meetings = tmp_path / "rendered"
    (meetings / script.id).mkdir(parents=True)
    (meetings / script.id / "transcript.md").write_text("# Transcript — real\n", encoding="utf-8")
    summarizer = FakeSummarizer()
    run_summary_eval(
        summarizer,
        FakeJudge(JUDGMENT),
        None,
        tmp_path / "scripts",
        meetings,
        tmp_path / "out.json",
        save=True,
        summaries_dir=None,
    )
    assert summarizer.inputs == [("# Transcript — real\n", None)]
    assert json.loads((tmp_path / "out.json").read_text())["transcripts"] == "rendered"


def test_stale_summaries_are_cleared(tmp_path: Path, script: MeetingScript) -> None:
    write_script(tmp_path / "scripts", script)
    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "gone-en.md").write_text("old", encoding="utf-8")
    run_summary_eval(
        FakeSummarizer(),
        FakeJudge(JUDGMENT),
        None,
        tmp_path / "scripts",
        None,
        tmp_path / "out.json",
        save=False,
        summaries_dir=runs,
    )
    assert sorted(p.name for p in runs.iterdir()) == ["sample-pt.md"]


def test_cli_reads_relative_paths_from_the_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_run(*args: object, **kwargs: object) -> None:
        seen["args"] = args

    monkeypatch.setattr(eval_cli, "run_summary_eval", fake_run)
    result = CliRunner().invoke(
        app, ["eval", "summary", "--transcripts", "fixtures/rendered/headset"]
    )
    assert result.exit_code == 0, result.output
    _, _, _, scripts, transcripts, out = seen["args"]
    assert scripts == eval_cli.REPO / "fixtures" / "meetings"
    assert transcripts == eval_cli.REPO / "fixtures" / "rendered" / "headset"
    assert out == eval_cli.REPO / "evals" / "baselines" / "summary.headset.json"


@pytest.mark.parametrize(
    ("argv", "kind"),
    [([], "SummarizeScript"), (["--summarizer", "backend"], "LLMSummarizer")],
)
def test_cli_picks_the_summarizer(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], kind: str
) -> None:
    seen: dict[str, object] = {}

    def fake_run(*args: object, **kwargs: object) -> None:
        seen["summarizer"] = args[0]

    monkeypatch.setattr(eval_cli, "run_summary_eval", fake_run)
    result = CliRunner().invoke(app, ["eval", "summary", *argv])
    assert result.exit_code == 0, result.output
    assert type(seen["summarizer"]).__name__ == kind
