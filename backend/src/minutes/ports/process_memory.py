"""Reading the memory of a running job, all its processes included."""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProcessMemory:
    """What one process holds in memory at one moment, in bytes."""

    pid: int
    name: str
    footprint: int  # now, the GPU's buffers included
    highest_footprint: int  # the most since the process started, kept by the system
    neural: int  # now, for the Neural Engine; not part of the footprint


# The live processes of a process group. A process that ended is not in the list.
ReadGroupMemory = Callable[[int], list[ProcessMemory]]
