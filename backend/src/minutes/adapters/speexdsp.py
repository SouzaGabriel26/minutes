"""`EchoCanceller` over Homebrew's `libspeexdsp` (installed by setup.sh), loaded with
ctypes: the same kind of canceller calls use, run on 20 ms frames."""

import ctypes
import ctypes.util
from array import array
from pathlib import Path

from minutes.ports.echo_canceller import FRAME

RATE = 16_000
TAIL = 8_000  # 500 ms of echo path (room reverb + device latency)

SPEEX_ECHO_SET_SAMPLING_RATE = 24
SPEEX_PREPROCESS_SET_DENOISE = 0
SPEEX_PREPROCESS_SET_ECHO_STATE = 24

# Apple Silicon, then Intel Homebrew. The app runs with a minimal environment, so
# the library is looked up at these paths before the system's search.
HOMEBREW_PATHS = ("/opt/homebrew/lib/libspeexdsp.dylib", "/usr/local/lib/libspeexdsp.dylib")


class SpeexDSP:
    """Implements `minutes.ports.echo_canceller.EchoCanceller`."""

    def __init__(self, lib: ctypes.CDLL) -> None:
        lib.speex_echo_state_init.restype = ctypes.c_void_p
        lib.speex_echo_state_init.argtypes = [ctypes.c_int, ctypes.c_int]
        lib.speex_echo_cancellation.argtypes = [ctypes.c_void_p] + [ctypes.c_void_p] * 3
        lib.speex_echo_ctl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        lib.speex_echo_state_destroy.argtypes = [ctypes.c_void_p]
        lib.speex_preprocess_state_init.restype = ctypes.c_void_p
        lib.speex_preprocess_state_init.argtypes = [ctypes.c_int, ctypes.c_int]
        lib.speex_preprocess_ctl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        lib.speex_preprocess_run.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.speex_preprocess_state_destroy.argtypes = [ctypes.c_void_p]
        self._lib = lib

    def cancel(self, mic: array, reference: array, *, suppress_residual: bool) -> array:
        if len(reference) != len(mic):
            raise ValueError("mic and reference must have the same length")
        lib = self._lib
        echo = lib.speex_echo_state_init(FRAME, TAIL)
        pre = lib.speex_preprocess_state_init(FRAME, RATE)
        try:
            rate, off = ctypes.c_int(RATE), ctypes.c_int(0)
            lib.speex_echo_ctl(echo, SPEEX_ECHO_SET_SAMPLING_RATE, ctypes.byref(rate))
            lib.speex_preprocess_ctl(pre, SPEEX_PREPROCESS_SET_DENOISE, ctypes.byref(off))
            if suppress_residual:
                lib.speex_preprocess_ctl(
                    pre, SPEEX_PREPROCESS_SET_ECHO_STATE, ctypes.c_void_p(echo)
                )

            usable = len(mic) - len(mic) % FRAME
            out = array("h", bytes(2 * len(mic)))
            out[usable:] = mic[usable:]
            # The buffers are passed by address, so they must not be resized below.
            mic_addr, ref_addr, out_addr = (a.buffer_info()[0] for a in (mic, reference, out))
            for i in range(0, usable, FRAME):
                byte = 2 * i
                lib.speex_echo_cancellation(echo, mic_addr + byte, ref_addr + byte, out_addr + byte)
                if suppress_residual:
                    lib.speex_preprocess_run(pre, out_addr + byte)
            return out
        finally:
            lib.speex_preprocess_state_destroy(pre)
            lib.speex_echo_state_destroy(echo)


def load_speexdsp() -> SpeexDSP | None:
    """The canceller, or None when speexdsp is not installed."""
    found = [p for p in HOMEBREW_PATHS if Path(p).exists()]
    path = found[0] if found else ctypes.util.find_library("speexdsp")
    return None if path is None else SpeexDSP(ctypes.CDLL(path))
