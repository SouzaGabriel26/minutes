"""The summary eval's gate: repeated runs against the baseline, within a tolerance."""

import pytest

from minutes.evals.summary import Score
from minutes.evals.summary_gate import gate, gate_lines, one_item, tolerance


def recall(found: int, gold: int = 20) -> Score:
    return Score(gold=gold, items=gold, matched_items=found, found=found)


def check(metric: str, current: list[Score], reference: list[Score]):
    return next(c for c in gate(current, reference) if c.metric == metric)


def test_two_identical_runs_pass() -> None:
    runs = [recall(18), recall(18)]
    assert not any(c.failed for c in gate(runs, runs))


def test_the_tolerance_is_never_below_one_item() -> None:
    assert one_item([recall(18)], "quote_recall") == pytest.approx(1 / 20)
    assert tolerance([recall(18), recall(18)], "quote_recall") == pytest.approx(0.05)
    # One item fewer is noise, two is a drop.
    assert not check("quote_recall", [recall(17)], [recall(18)]).failed
    assert check("quote_recall", [recall(16)], [recall(18)]).failed


def test_a_noisy_baseline_widens_the_tolerance() -> None:
    reference = [recall(20), recall(16)]  # spread 0.2, mean 0.9
    assert tolerance(reference, "quote_recall") == pytest.approx(0.2)
    assert not check("quote_recall", [recall(15)], reference).failed  # 0.75: within
    assert check("quote_recall", [recall(13)], reference).failed  # 0.65: beyond


def test_the_gate_compares_means() -> None:
    reference = [recall(18), recall(18)]
    assert not check("quote_recall", [recall(20), recall(16)], reference).failed
    assert check("quote_recall", [recall(16), recall(15)], reference).failed


def test_better_is_never_a_failure() -> None:
    assert not check("quote_recall", [recall(20)], [recall(10)]).failed


def test_precision_counts_items() -> None:
    reference = [Score(gold=20, items=10, matched_items=10, found=10)]
    worse = [Score(gold=20, items=10, matched_items=8, found=10)]
    c = check("quote_precision", worse, reference)
    assert c.tolerance == pytest.approx(0.1)
    assert c.failed


def test_no_reference_or_no_items_gives_no_checks() -> None:
    assert gate([recall(1)], []) == []
    empty = Score(gold=0, items=0, matched_items=0, found=0)
    assert gate([empty], [empty]) == []


def test_lines_mark_the_failures() -> None:
    lines = gate_lines(gate([recall(10)], [recall(20)]), 1, 1)
    assert lines[0].startswith("Gate: by quote and owner, mean of 1 run(s)")
    assert any(ln.startswith("* quote_recall     0.50 (baseline 1.00, -0.50") for ln in lines)
