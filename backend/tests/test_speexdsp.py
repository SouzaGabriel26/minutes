"""The speexdsp adapter on synthetic audio. Skipped where the library is missing
(Linux CI); on a Mac set up with setup.sh it runs."""

import random
from array import array

import pytest

from minutes.adapters.speexdsp import load_speexdsp
from minutes.audio_prep.levels import rms
from minutes.ports.echo_canceller import FRAME, EchoCanceller

canceller = load_speexdsp()
pytestmark = pytest.mark.skipif(canceller is None, reason="speexdsp not installed")


def test_cancels_an_echo_of_the_reference() -> None:
    assert canceller is not None
    port: EchoCanceller = canceller
    rnd = random.Random(0)
    reference = array("h", (int(rnd.gauss(0, 3000)) for _ in range(10 * 16_000 + 100)))
    mic = array("h", (int(0.3 * s) for s in reference))
    for suppress in (False, True):
        out = port.cancel(mic, reference, suppress_residual=suppress)
        assert len(out) == len(mic)
        assert out[-100:] == mic[-100:]  # the trailing partial frame is copied through
        # After a few seconds of adaptation, most of the echo is gone.
        assert rms(out[5 * 16_000 : 10 * 16_000]) < rms(mic) / 4


def test_rejects_mismatched_lengths() -> None:
    assert canceller is not None
    with pytest.raises(ValueError):
        canceller.cancel(array("h", [0] * FRAME), array("h"), suppress_residual=False)
