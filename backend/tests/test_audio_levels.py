"""The pure-Python replacement for `audioop.rms`."""

import random
from array import array

import pytest

from minutes.audio_prep.levels import rms, window_rms


def test_rms_truncates_like_audioop() -> None:
    assert rms(array("h", [3, 4])) == 3  # sqrt(12.5) = 3.54
    assert rms(array("h", [1000] * 320)) == 1000
    assert rms(array("h", [-1000, 1000])) == 1000


def test_rms_of_nothing_is_zero() -> None:
    assert rms(array("h")) == 0


def test_rms_handles_full_scale_without_overflow() -> None:
    assert rms(array("h", [-32768] * 4_800_000)) == 32768  # 5 minutes at 16 kHz


def test_window_rms_skips_the_last_window_like_aec_py() -> None:
    samples = array("h", [10] * 4 + [20] * 4 + [30] * 4 + [40] * 2)
    assert window_rms(samples, 4) == [10, 20, 30]
    # Exactly three windows: the last full one is skipped too.
    assert window_rms(samples[:12], 4) == [10, 20]
    assert window_rms(array("h", [5] * 3), 4) == []


def test_matches_audioop_when_available() -> None:
    audioop = pytest.importorskip("audioop")  # removed in Python 3.13
    rnd = random.Random(0)
    for n in (1, 2, 3, 160, 320, 16_000):
        for amp in (1, 100, 32_767):
            samples = array("h", [rnd.randint(-amp, amp) for _ in range(n)])
            assert rms(samples) == audioop.rms(samples.tobytes(), 2)
