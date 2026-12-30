"""What a transcription job costs: its time, and the peak of its memory.

The job runs as the app runs it, `minutes transcribe` in a process group of its own, so
the numbers hold every process it starts (`whisper-cli`, `speech`, `ffmpeg`) and nothing
of the eval that measures it. The memory of the whole group is read many times a second:
two processes that peak at the same moment add up, two that take turns do not.
"""

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from minutes.ports.process_memory import ProcessMemory, ReadGroupMemory
from minutes.ports.transcriber import TranscriptionError

# The highest moment of a job lasts about a second (#187): 20 readings of it.
SAMPLE_S = 0.05
LOG = "process.log"  # the name the app gives it


@dataclass(frozen=True, slots=True)
class JobCost:
    seconds: float
    peak: int  # bytes, every process of the job added up at its highest moment
    peak_at: float  # seconds after the start
    at_peak: tuple[ProcessMemory, ...]  # the largest first
    # The most any single process held, by the system's own count. The system sees every
    # moment, so a value above `peak` means the readings missed the highest one.
    largest_process: int
    neural_peak: int  # bytes of the Neural Engine, not part of `peak`
    samples: int
    longest_gap: float  # seconds between two readings: a shorter peak can be missed


class GroupSampler:
    """Adds up readings of a process group, one `read` at a time."""

    def __init__(self, read: ReadGroupMemory, clock: Callable[[], float] = time.monotonic) -> None:
        self._read = read
        self._clock = clock
        self._started = self._last = clock()
        self._peak = self._largest = self._neural = self._samples = 0
        self._peak_at = self._gap = 0.0
        self._at_peak: tuple[ProcessMemory, ...] = ()

    def sample(self, pgid: int) -> None:
        now = self._clock()
        processes = self._read(pgid)
        self._gap = max(self._gap, now - self._last)
        self._last = now
        if not processes:
            return
        self._samples += 1
        self._largest = max(self._largest, *(p.highest_footprint for p in processes))
        self._neural = max(self._neural, sum(p.neural for p in processes))
        total = sum(p.footprint for p in processes)
        if total > self._peak:
            self._peak, self._peak_at = total, now - self._started
            self._at_peak = tuple(sorted(processes, key=lambda p: -p.footprint))

    def cost(self, seconds: float) -> JobCost:
        return JobCost(
            seconds,
            self._peak,
            self._peak_at,
            self._at_peak,
            self._largest,
            self._neural,
            self._samples,
            self._gap,
        )


class MeasuredJob:
    """Implements `minutes.ports.transcriber.Transcriber` with the job the app runs, and
    keeps what the last one cost. `command` is what comes before the folder and the
    language, so the same class can run the backend of another checkout."""

    def __init__(self, command: Sequence[str], read: ReadGroupMemory) -> None:
        self._command = list(command)
        self._read = read
        self.last: JobCost | None = None

    def transcribe(self, folder: Path, language: str) -> None:
        self.last = None
        command = [*self._command, str(folder.resolve()), language]
        log = folder / LOG
        with log.open("wb") as out:
            sampler = GroupSampler(self._read)
            started = time.monotonic()
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                env={**os.environ, "MINUTES_KEEP_AUDIO": "1"},
                start_new_session=True,  # its own group: what is measured, and what is stopped
            )
            done = threading.Event()
            failed: list[Exception] = []

            def watch() -> None:
                try:
                    while not done.is_set():
                        sampler.sample(process.pid)
                        done.wait(SAMPLE_S)
                except Exception as e:  # reported below: a peak half watched is not a peak
                    failed.append(e)

            watcher = threading.Thread(target=watch, daemon=True)
            try:
                watcher.start()  # inside: an interrupt from here on must stop the job
                code = process.wait()
                seconds = time.monotonic() - started
            except BaseException:
                # Ctrl-C reaches only this process, since the job has its own group.
                _stop(process)
                raise
            finally:
                done.set()
                if watcher.ident is not None:
                    watcher.join()
        if code != 0:
            lines = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
            raise TranscriptionError(lines[-1] if lines else f"the job exited {code}")
        if failed:
            raise TranscriptionError(f"the job's memory could not be read: {failed[0]}")
        cost = sampler.cost(seconds)
        if not cost.samples:
            raise TranscriptionError("the job's memory was never read")
        self.last = cost


def _stop(process: "subprocess.Popen[bytes]") -> None:
    """Ends the job and everything it started, as the app's Cancel does."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    except ProcessLookupError:
        pass
