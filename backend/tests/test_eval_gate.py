from pathlib import Path

import pytest

from minutes.domain.evaluation import EvalReport, Summary
from minutes.evals.gate import (
    Measurement,
    SummaryScores,
    answer_measurements,
    check,
    check_all,
    failed,
    retrieval_measurements,
    summary_measurements,
    transcription_measurements,
)
from minutes.evals.names import NameScore
from minutes.evals.retrieval import FactResult, QuestionResult
from minutes.evals.summary import Score
from minutes.evals.thresholds import Threshold, decode_thresholds
from test_eval_answers import run_of

REPO = Path(__file__).resolve().parents[2]


def test_the_committed_thresholds_decode() -> None:
    gates = decode_thresholds((REPO / "evals" / "thresholds.toml").read_text(encoding="utf-8"))
    assert "ideal" in gates.summary_sources
    ids = [t.id for t in gates.metrics]
    assert "transcription.all.wer" in ids
    # The summary's gate is the quote match; the judge is only reported.
    assert all(not t.gate for t in gates.metrics if t.metric.startswith("judge_"))
    assert any(t.gate for t in gates.metrics if t.metric.startswith("quote_"))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[[metric]]\nid = 'wer'\n", "id"),
        ("[[metric]]\nid = 'transcription.all.wer'\nmin = 0.1\nmax = 0.2\n", "not both"),
        (
            "[[metric]]\nid = 'transcription.all.wer'\n[[metric]]\nid = 'transcription.all.wer'\n",
            "listed twice",
        ),
        ("[[metric]]\nid = 'summary.speakers.quote_recall'\n", "not in summary.sources"),
        ("[[metric]]\nid = 'transcription.all.wer'\nfloor = 0.1\n", "floor"),
        ("[[metric]\n", "invalid"),
    ],
)
def test_malformed_thresholds_say_why(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        decode_thresholds(text)


WER = Threshold("transcription.all.wer", max=0.15)
RECALL = Threshold("summary.ideal.quote_recall", min=0.9, tolerance=0.04)


def lower(current: float | None, baseline: float | None, tolerance: float = 0.0) -> Measurement:
    return Measurement(current, baseline, tolerance, higher_is_better=False)


def test_within_tolerance_passes_and_past_it_fails() -> None:
    assert check(WER, lower(0.07, 0.068, 0.005)).status == "pass"
    row = check(WER, lower(0.08, 0.068, 0.005))
    assert row.status == "fail"
    assert "worse than the baseline by 1.2 pp (tolerance 0.5 pp)" in row.note
    assert row.delta == pytest.approx(0.012)
    assert check(WER, lower(0.05, 0.068, 0.005)).status == "better"


def test_the_floor_fails_even_without_a_baseline() -> None:
    assert check(WER, lower(0.16, None)).note == "above the ceiling 15.0%"
    assert check(RECALL, Measurement(0.85, None, 0.0, True)).note == "below the floor 90.0%"


def test_the_toml_tolerance_is_a_minimum_over_the_measured_one() -> None:
    # One item of 28 lost: within the toml's tolerance of 0.04.
    assert check(RECALL, Measurement(27 / 28, 1.0, 0.0, True)).status == "pass"
    assert check(RECALL, Measurement(26 / 28, 1.0, 0.0, True)).status == "fail"
    assert check(RECALL, Measurement(26 / 28, 1.0, 0.1, True)).tolerance == 0.1


def test_an_ungated_metric_is_only_reported() -> None:
    row = check(Threshold("summary.ideal.judge_recall", gate=False), Measurement(0.5, 1.0, 0, True))
    assert row.status == "report"
    assert "worse than the baseline" in row.note


def test_what_did_not_run_is_skipped_but_what_ran_must_be_measured() -> None:
    names = Threshold("summary.headset.names_accuracy", min=0.75)
    rows = check_all([WER, RECALL, names], {}, ran={"transcription", "summary.headset"})
    assert [r.status for r in rows] == ["fail", "skipped", "fail"]
    assert rows[0].note == "could not be measured"


def report(wer: float, spread: float = 0.0, seconds: float = 10.0, chip: str = "M2") -> EvalReport:
    runs = ({"wer": wer, "seconds": seconds}, {"wer": wer + spread, "seconds": seconds})
    results = {"headset/a": Summary(runs), "all": Summary(runs)}
    return EvalReport(None, "minutes transcribe", {"chip": chip}, results)  # type: ignore[arg-type]


def test_transcription_measurements_use_the_baselines_spread() -> None:
    measured = transcription_measurements(report(0.07), report(0.05, spread=0.02), True)
    wer = measured["transcription.all.wer"]
    assert (wer.baseline, wer.tolerance) == (pytest.approx(0.06), pytest.approx(0.02))
    assert measured["transcription.headset/a.seconds"].baseline == 10.0


def test_time_is_not_compared_across_machines() -> None:
    measured = transcription_measurements(report(0.07), report(0.07), same_machine=False)
    assert measured["transcription.all.seconds"].baseline is None
    assert measured["transcription.all.wer"].baseline is not None


A = frozenset({"a"})


def test_a_summary_baseline_over_other_fixtures_is_not_compared() -> None:
    now = SummaryScores(Score(4, 4, 3, 3), None, (), frozenset({"a", "new"}))
    measured = summary_measurements("ideal", now, SummaryScores(Score(4, 4, 4, 4), None, (), A))
    assert measured["summary.ideal.judge_recall"].baseline is None


def test_summary_measurements_cover_quotes_and_names_when_structured() -> None:
    now = SummaryScores(Score(4, 4, 3, 3), NameScore(2, 2, 1), (Score(4, 4, 4, 4),) * 2, A)
    before = SummaryScores(Score(4, 4, 4, 4), None, (), A)
    measured = summary_measurements("headset", now, before)
    assert measured["summary.headset.judge_recall"] == Measurement(0.75, 1.0, 0.0, True)
    # A baseline saved before the quote gate has no repeats: no quote baseline.
    assert measured["summary.headset.quote_recall"] == Measurement(1.0, None, 0.0, True)
    assert measured["summary.headset.names_accuracy"].current == 0.5
    free_form = summary_measurements("ideal", SummaryScores(Score(1, 1, 1, 1), None, (), A), None)
    assert set(free_form) == {"summary.ideal.judge_precision", "summary.ideal.judge_recall"}


def test_the_quote_match_is_the_mean_of_its_repeats_with_the_gates_tolerance() -> None:
    now = SummaryScores(Score(4, 4, 4, 4), None, (Score(4, 4, 2, 2), Score(4, 4, 4, 4)), A)
    before = SummaryScores(Score(4, 4, 4, 4), None, (Score(4, 4, 4, 4), Score(4, 4, 3, 3)), A)
    recall = summary_measurements("ideal", now, before)["summary.ideal.quote_recall"]
    assert (recall.current, recall.baseline) == (0.75, 0.875)
    # The baseline's spread (0.25) beats one item (0.25 of 4): the drop of 0.125 passes.
    assert recall.tolerance == 0.25
    assert check(Threshold("summary.ideal.quote_recall"), recall).status == "pass"


def test_the_committed_summary_baselines_read_as_gate_scores() -> None:
    from minutes.evals.baseline_json import decode_aggregate

    for name in ("summary.json", "summary.headset.json"):
        text = (REPO / "evals" / "baselines" / name).read_text(encoding="utf-8")
        judge, _, fixtures = decode_aggregate(text)
        assert judge.gold > 0
        assert "daily-en" in fixtures
    with pytest.raises(ValueError, match="schema_version"):
        decode_aggregate('{"schema_version": 1}')


def test_the_gate_allows_one_question_and_the_spread_of_the_baseline() -> None:
    steady = run_of((True,) * 4, (True,) * 4)
    now = run_of((True, True, True, False))
    correct = answer_measurements(now, steady)["answers.all.correct"]
    assert (correct.current, correct.baseline, correct.tolerance) == (0.75, 1.0, 0.25)
    wide = run_of((True,) * 4, (True, True, False, False))
    correct = answer_measurements(now, wide)["answers.all.correct"]
    assert (correct.baseline, correct.tolerance) == (0.75, 0.5)
    assert answer_measurements(now, None)["answers.all.correct"].baseline is None
    fewer = run_of((True, True))
    assert answer_measurements(now, fewer)["answers.all.correct"].baseline is None
    assert not answer_measurements(now, None)["answers.all.tokens"].higher_is_better


def test_no_question_about_facts_fails_the_gate_alone() -> None:
    gates = decode_thresholds((REPO / "evals" / "thresholds.toml").read_text(encoding="utf-8"))
    gated = [t for t in gates.metrics if t.id in ("answers.all.correct", "answers.all.facts")]
    baseline = run_of((True,) * 29)
    assert len(baseline.rows) == 29
    for wrong in range(29):
        now = run_of(tuple(n != wrong for n in range(29)))
        assert not failed(check_all(gated, answer_measurements(now, baseline), {"answers"}))


def test_search_is_allowed_to_move_one_fact() -> None:
    def found(*ranks: int, id: str = "q") -> list[QuestionResult]:
        return [QuestionResult(id, "decision", "en", tuple(FactResult(r, r) for r in ranks))]

    recall = retrieval_measurements(found(1, 9), found(1, 2))["retrieval.all.recall_at_8"]
    assert (recall.current, recall.baseline, recall.tolerance) == (0.5, 1.0, 0.5)
    other = retrieval_measurements(found(1, 9), found(1, 2, id="old"))["retrieval.all.mrr"]
    assert other.baseline is None
