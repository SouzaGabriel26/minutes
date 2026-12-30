"""The memory of a process group on macOS, as Activity Monitor counts it.

It reads each process's physical footprint with `proc_pid_rusage`. The resident size
(`ps`, `ru_maxrss`) is the wrong number here: it counts a model file mapped from disk,
which macOS can drop at any time, and misses the buffers of the GPU, which on Apple
Silicon come from the same memory. macOS charges those buffers to the footprint of the
process that made them. The Neural Engine's memory has a counter of its own, so it is
reported beside the footprint, never added to it silently.
"""

import ctypes
import sys
from functools import cache

from minutes.ports.process_memory import ProcessMemory

# <sys/proc_info.h> and <sys/resource.h>
_PROC_PGRP_ONLY = 2
_RUSAGE_INFO_V6 = 6  # macOS 13 and later
_NAME_BYTES = 64
# Far more processes than a job starts: at most three voices and one Whisper at a time.
_MAX_PIDS = 1024


class _RusageInfoV6(ctypes.Structure):
    """`struct rusage_info_v6`. Only the named counters are read."""

    _fields_ = [
        ("uuid", ctypes.c_uint8 * 16),
        ("_before_footprint", ctypes.c_uint64 * 7),
        ("phys_footprint", ctypes.c_uint64),
        ("_before_lifetime", ctypes.c_uint64 * 20),
        ("lifetime_max_phys_footprint", ctypes.c_uint64),
        ("_before_neural", ctypes.c_uint64 * 15),
        ("neural_footprint", ctypes.c_uint64),
        ("lifetime_max_neural_footprint", ctypes.c_uint64),
        # The end of the struct has grown inside version 6: room for more than today's.
        ("_rest", ctypes.c_uint64 * 32),
    ]


def supported() -> bool:
    return sys.platform == "darwin"


@cache
def _libproc() -> ctypes.CDLL:
    return ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)


def group_memory(pgid: int) -> list[ProcessMemory]:
    """Every process of the group that is alive now. One that ends while it is being
    read is left out."""
    lib = _libproc()
    pids = (ctypes.c_int * _MAX_PIDS)()
    size = lib.proc_listpids(_PROC_PGRP_ONLY, pgid, pids, ctypes.sizeof(pids))
    found = []
    for pid in pids[: max(size, 0) // ctypes.sizeof(ctypes.c_int)]:
        usage = _RusageInfoV6()
        if pid <= 0 or lib.proc_pid_rusage(pid, _RUSAGE_INFO_V6, ctypes.byref(usage)) != 0:
            continue
        name = ctypes.create_string_buffer(_NAME_BYTES)
        lib.proc_name(pid, name, _NAME_BYTES)
        found.append(
            ProcessMemory(
                pid,
                name.value.decode("utf-8", errors="replace") or "?",
                usage.phys_footprint,
                usage.lifetime_max_phys_footprint,
                usage.neural_footprint,
            )
        )
    return found
