import pytest

from minutes.evals.calibration import calibrate, calibration_lines
from minutes.evals.names import NamedLabel
from minutes.summary.names import SHOW_NAME


def label(score: float | None, right: bool, name: str | None = "X") -> NamedLabel:
    return NamedLabel("Them (Speaker 1)", "Ana", name, score, (score or 0) >= SHOW_NAME, right)


def test_brier_buckets_and_sweep() -> None:
    named = [
        label(1.0, True),
        label(0.95, True),
        label(0.8, True),
        label(0.8, False),
        label(0.6, True),
        label(0.3, False),
        label(None, False, name=None),  # unnamed: has a person, no score
    ]
    c = calibrate(named)
    assert c.scored == 6
    assert c.brier == pytest.approx((0 + 0.0025 + 0.04 + 0.64 + 0.16 + 0.09) / 6)
    assert [(b.names, b.right) for b in c.buckets] == [(1, 0), (1, 1), (2, 1), (2, 2)]
    at = {cut.threshold: cut for cut in c.sweep}
    assert (at[SHOW_NAME].shown, at[SHOW_NAME].right, at[SHOW_NAME].labels) == (4, 3, 7)
    assert at[0.5].accuracy == pytest.approx(4 / 7)
    assert at[0.9].precision == 1.0

    lines = calibration_lines(c)
    assert lines[0].startswith("6 scored names, Brier score 0.155")
    assert "| [0.90, 1.00] | 2 | 2 (100%) |" in lines
    assert any(line.startswith(f"| ≥ {SHOW_NAME:.2f} (now) | 43% | 75% | 4 |") for line in lines)


def test_no_scored_names() -> None:
    c = calibrate([label(None, False, name=None)])
    assert (c.scored, c.brier) == (0, None)
    assert calibration_lines(c) == ["No scored names."]
