"""Acoustic echo cancellation: removes from the mic what the speakers played.

The only adapter is speexdsp through ctypes (`adapters/speexdsp.py`); tests use
fakes, so the echo stage's decisions and cancel safety run without the library."""

from array import array
from typing import Protocol

FRAME = 320  # samples per call: 20 ms at 16 kHz


class EchoCanceller(Protocol):
    def cancel(self, mic: array, reference: array, *, suppress_residual: bool) -> array:
        """`mic` minus the echo of `reference` (same length, 16 kHz int16 samples,
        reference already aligned to arrive just before its echo). Starts from a
        fresh state on every call. `suppress_residual` adds a second pass that also
        lowers what the linear canceller left; without it, only sound that matches
        the reference is removed. A trailing part shorter than `FRAME` is copied
        through unchanged."""
        ...
