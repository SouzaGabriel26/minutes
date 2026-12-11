"""Signal levels of 16-bit samples, replacing `audioop.rms` (removed in Python 3.13).

`rms` reproduces `audioop.rms(data, 2)` exactly, so the echo stage takes the same
keep/skip decisions as `scripts/aec.py`: audioop sums the squares exactly (in a
double, which holds any 5-minute file's sum without rounding), divides by the
sample count and truncates the square root. `math.sumprod` sums the squares in
C on Python integers, so it is exact and fast without numpy."""

import math
from array import array


def rms(samples: array) -> int:
    """Root mean square, truncated to an int like audioop. 0 for no samples."""
    if not samples:
        return 0
    return int(math.sqrt(math.sumprod(samples, samples) / len(samples)))


def window_rms(samples: array, size: int) -> list[int]:
    """`rms` of consecutive `size`-sample windows. Like the `range` loops in aec.py,
    it stops one window early: the last full window is skipped along with any
    partial one, so the numbers line up with the script's."""
    return [rms(samples[i : i + size]) for i in range(0, len(samples) - size, size)]
