import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from minutes.cli import app
from minutes.domain.script import MeetingScript
from minutes.domain.summary import (
    ActionItem,
    Evidence,
    SpeakerIdentity,
    StructuredSummary,
    Summary,
)
from minutes.evals import cli as eval_cli
from minutes.evals.baseline_json import AGGREGATE, decode_scores, encode_run
from minutes.evals.cli import run_summary_eval
from minutes.evals.judge import Judgment, SummaryItem
from minutes.evals.report import report_lines
from minutes.evals.summary import Run, Score, aggregate, evaluate, evaluate_quotes, score_kind
from minutes.formats.script_json import encode_script
from minutes.ports.summarizer import SummaryError


class FakeSummarizer:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.inputs: list[tuple[str, str | None]] = []

    def summarize(
        self, transcript_md: str, notes_md: str | None, attendees=(), named=None
    ) -> Summary:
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


class StructuredSummarizer:
    """A Phase 2 summary: Bruno's task quoted, and one item the quote check dropped."""

    def __init__(self, owner: str = "Bruno") -> None:
        self.owner = owner

    def summarize(
        self, transcript_md: str, notes_md: str | None, attendees=(), named=None
    ) -> Summary:
        item = ActionItem(
            self.owner, "testes de pagamento", None, Evidence(0, "termino os testes de pagamento")
        )
        structured = StructuredSummary("Sync", "pt", "x", (), (), (item,))
        return Summary("# Sync\n", structured, ("action item Me — 'x': quote not found",))


def test_a_structured_summary_is_also_matched_by_quote(script: MeetingScript) -> None:
    result = evaluate(script, StructuredSummarizer(), FakeJudge(JUDGMENT))
    assert result.quotes is not None
    assert result.quotes.match.score == Score(gold=1, items=1, matched_items=1, found=1)
    assert result.quotes.dropped == 1
    assert result.quotes.owner_misses == ()
    assert evaluate(script, FakeSummarizer(), FakeJudge(JUDGMENT)).quotes is None


def test_the_gate_match_needs_the_owner_as_summary_md_shows_it(script: MeetingScript) -> None:
    def owned(summarizer: StructuredSummarizer) -> Score:
        result = evaluate(script, summarizer, FakeJudge(JUDGMENT))
        assert result.quotes is not None
        return result.quotes.owned.score

    assert owned(StructuredSummarizer("Bruno")) == Score(1, 1, 1, 1)
    assert owned(StructuredSummarizer("bruno lima")) == Score(1, 1, 1, 1)
    assert owned(StructuredSummarizer("Ana")) == Score(1, 1, 0, 0)
    # An unnamed label is not an owner the reader can act on.
    assert owned(StructuredSummarizer("Them (Speaker 1)")) == Score(1, 1, 0, 0)
    # A label the summary named is read as its name.
    assert owned(NamedLabelSummarizer("Bruno")) == Score(1, 1, 1, 1)
    assert owned(NamedLabelSummarizer("Caio")) == Score(1, 1, 0, 0)


class NamedLabelSummarizer(StructuredSummarizer):
    """Bruno's task given to "Them (Speaker 1)", a label the summary names `name`."""

    def __init__(self, name: str) -> None:
        super().__init__("Them (Speaker 1)")
        self.name = name

    def summarize(
        self, transcript_md: str, notes_md: str | None, attendees=(), named=None
    ) -> Summary:
        summary = super().summarize(transcript_md, notes_md)
        assert summary.structured is not None
        speaker = SpeakerIdentity("Them (Speaker 1)", self.name, None, None, "high")
        structured = replace(summary.structured, speakers=(speaker,))
        return replace(summary, structured=structured)


def test_the_user_owns_tasks_as_me(script: MeetingScript) -> None:
    user_task = replace(
        script.action_items[0], owner=script.you, quote="eu termino os testes de pagamento"
    )
    mine = replace(script, action_items=(user_task,))
    for owner, found in (("Me", 1), ("Ana Souza", 1), ("Bruno", 0)):
        result = evaluate(mine, StructuredSummarizer(owner), FakeJudge(Judgment(())))
        assert result.quotes is not None
        assert result.quotes.owned.score.found == found, owner


def test_a_repeat_is_scored_in_code_without_the_judge(script: MeetingScript) -> None:
    quotes = evaluate_quotes(script, StructuredSummarizer())
    assert quotes is not None
    assert quotes.owned.score == Score(1, 1, 1, 1)
    assert evaluate_quotes(script, FakeSummarizer()) is None


def test_a_task_found_by_quote_but_not_by_the_judge_is_an_owner_miss(
    script: MeetingScript,
) -> None:
    result = evaluate(script, StructuredSummarizer("Them (Speaker 1)"), FakeJudge(Judgment(())))
    assert result.action_items.missed == ("Bruno Lima: Terminar os testes de pagamento",)
    assert result.quotes is not None
    assert result.quotes.owner_misses == result.action_items.missed


def test_quote_metrics_round_trip_and_older_files_still_read(script: MeetingScript) -> None:
    result = evaluate(script, StructuredSummarizer(), FakeJudge(JUDGMENT))
    run = Run(datetime(2026, 12, 14, tzinfo=UTC), "ideal", "judge-model", (result,))
    data = json.loads(encode_run(run))
    assert data["aggregate"]["quote_match"]["recall"] == 1.0
    assert data["fixtures"][0]["quotes"]["dropped"] == 1
    for fixture in data["fixtures"]:
        del fixture["quotes"]
    del data["aggregate"]["quote_match"]
    assert decode_scores(json.dumps(data))["sample-pt"] == result.action_items.score


def test_report_shows_the_quote_match_under_the_judge(script: MeetingScript) -> None:
    result = evaluate(script, StructuredSummarizer("X"), FakeJudge(Judgment(())))
    lines = report_lines([result], None)
    assert sum(" by quote  " in ln for ln in lines) == 2  # the fixture and the aggregate
    assert any("1/1 found, 1 failed the quote check" in ln for ln in lines)
    assert sum(" + owner  " in ln for ln in lines) == 2
    assert (
        "  sample-pt found by quote, wrong owner: Bruno Lima: Terminar os testes de pagamento"
        in lines
    )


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


def test_cli_scores_the_backend_summarizer(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_run(*args: object, **kwargs: object) -> None:
        seen["summarizer"] = args[0]

    monkeypatch.setattr(eval_cli, "run_summary_eval", fake_run)
    result = CliRunner().invoke(app, ["eval", "summary"])
    assert result.exit_code == 0, result.output
    assert type(seen["summarizer"]).__name__ == "LLMSummarizer"


def test_speaker_names_are_scored_with_the_attendees(script: MeetingScript) -> None:
    seen: list[tuple[str, ...]] = []

    class Recording(StructuredSummarizer):
        def summarize(
            self, transcript_md: str, notes_md: str | None, attendees=(), named=None
        ) -> Summary:
            seen.append(tuple(attendees))
            return super().summarize(transcript_md, notes_md)

    result = evaluate(script, Recording(), FakeJudge(JUDGMENT))
    you = next(p.name for p in script.participants if p.id == script.you)
    assert seen[0][0] == you and len(seen[0]) == len(script.participants)
    # One remote attendee and one remote label: named without the LLM, and right.
    assert result.names is not None
    assert (result.names.labels, result.names.shown, result.names.right) == (1, 1, 1)
    run = Run(datetime(2026, 12, 15, tzinfo=UTC), "ideal", "judge-model", (result,))
    data = json.loads(encode_run(run))
    assert data["aggregate"]["names"]["accuracy"] == 1.0
    assert data["fixtures"][0]["names"]["labels_named"][0]["right"] is True
    assert any("speaker names accuracy 1.00" in ln for ln in report_lines([result], None))


class CountingJudge(FakeJudge):
    def __init__(self, judgment: Judgment) -> None:
        super().__init__(judgment)
        self.calls = 0

    def judge(self, script: MeetingScript, summary: str) -> Judgment:
        self.calls += 1
        return super().judge(script, summary)


class Calls(StructuredSummarizer):
    def __init__(self, owner: str = "Bruno") -> None:
        super().__init__(owner)
        self.calls = 0

    def summarize(
        self, transcript_md: str, notes_md: str | None, attendees=(), named=None
    ) -> Summary:
        self.calls += 1
        return replace(super().summarize(transcript_md, notes_md), model="summary-model")


def gate_run(
    tmp_path: Path, summarizer: StructuredSummarizer, *, save: bool, repeats: int = 2
) -> None:
    run_summary_eval(
        summarizer,
        FakeJudge(JUDGMENT),
        None,
        tmp_path / "scripts",
        None,
        tmp_path / "summary.json",
        save=save,
        summaries_dir=None,
        repeats=repeats,
    )


def test_repeats_summarize_k_times_and_judge_once(tmp_path: Path, script: MeetingScript) -> None:
    write_script(tmp_path / "scripts", script)
    summarizer, judge = Calls(), CountingJudge(JUDGMENT)
    run_summary_eval(
        summarizer,
        judge,
        None,
        tmp_path / "scripts",
        None,
        tmp_path / "summary.json",
        save=True,
        summaries_dir=None,
        repeats=3,
    )
    assert (summarizer.calls, judge.calls) == (3, 1)
    data = json.loads((tmp_path / "summary.json").read_text())
    assert data["summary_model"] == "summary-model"
    assert data["judge_model"] == "judge-model"
    assert [r["recall"] for r in data["quote_repeats"]] == [1.0, 1.0, 1.0]
    assert data["aggregate"]["quote_owned"]["found"] == 1
    assert data["fixtures"][0]["quotes"]["owned"]["matched_items"] == 1


def test_unchanged_code_passes_the_gate_and_a_broken_summary_fails_it(
    tmp_path: Path, script: MeetingScript, capsys: pytest.CaptureFixture[str]
) -> None:
    # Two fixtures, so one item (the smallest tolerance) is not the whole dataset.
    write_script(tmp_path / "scripts", script)
    write_script(tmp_path / "scripts", replace(script, id="sample-2-pt"))
    gate_run(tmp_path, Calls(), save=True)
    gate_run(tmp_path, Calls(), save=False)  # no Exit: the same numbers pass
    assert "quote_recall     1.00 (baseline 1.00" in capsys.readouterr().out
    with pytest.raises(typer.Exit):
        gate_run(tmp_path, Calls("Ana"), save=False)  # every task to the wrong person
    assert "* quote_recall     0.00" in capsys.readouterr().out
    # Without --save a failing run leaves the baseline alone.
    assert json.loads((tmp_path / "summary.json").read_text())["quote_repeats"][0]["found"] == 2


def test_a_baseline_without_repeats_is_not_gated(
    tmp_path: Path, script: MeetingScript, capsys: pytest.CaptureFixture[str]
) -> None:
    write_script(tmp_path / "scripts", script)
    gate_run(tmp_path, Calls(), save=True)
    path = tmp_path / "summary.json"
    data = json.loads(path.read_text())
    del data["quote_repeats"]
    path.write_text(json.dumps(data))
    gate_run(tmp_path, Calls("Ana"), save=False)
    assert "no runs by quote and owner to gate on" in capsys.readouterr().out


class NotesSeen(Calls):
    def __init__(self) -> None:
        super().__init__()
        self.notes: list[str | None] = []

    def summarize(
        self, transcript_md: str, notes_md: str | None, attendees=(), named=None
    ) -> Summary:
        self.notes.append(notes_md)
        return super().summarize(transcript_md, notes_md, attendees, named)


def test_an_ablation_reports_a_drop_without_failing(
    tmp_path: Path, script: MeetingScript, capsys: pytest.CaptureFixture[str]
) -> None:
    write_script(tmp_path / "scripts", script)
    write_script(tmp_path / "scripts", replace(script, id="sample-2-pt"))
    gate_run(tmp_path, Calls(), save=True)
    seen = NotesSeen()
    run_summary_eval(
        Calls("Ana"),  # worse: every task to the wrong person
        FakeJudge(JUDGMENT),
        None,
        tmp_path / "scripts",
        None,
        tmp_path / "summary.json",
        save=False,
        summaries_dir=None,
        ablated=True,
    )
    out = capsys.readouterr().out
    assert "* quote_recall     0.00" in out
    assert "reported, not gated" in out
    run_summary_eval(
        seen,
        FakeJudge(JUDGMENT),
        None,
        tmp_path / "scripts",
        None,
        tmp_path / "summary.json",
        save=False,
        summaries_dir=None,
        without_notes=True,
        ablated=True,
    )
    assert seen.notes and all(n is None for n in seen.notes)


def test_cli_without_correction_makes_one_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_run(*args: object, **kwargs: object) -> None:
        seen["summarizer"], seen["kwargs"] = args[0], kwargs

    monkeypatch.setattr(eval_cli, "run_summary_eval", fake_run)
    result = CliRunner().invoke(
        app, ["eval", "summary", "--without", "correction", "--without", "notes"]
    )
    assert result.exit_code == 0, result.output
    assert seen["summarizer"]._max_attempts == 1
    assert seen["kwargs"]["without_notes"] is True
    assert seen["kwargs"]["ablated"] is True
    assert (
        CliRunner().invoke(app, ["eval", "summary", "--without", "notes", "--save"]).exit_code == 2
    )
