"""`minutes eval cost`: the job's time and the peak of all its processes together."""

import ctypes
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from minutes.adapters import macos_footprint
from minutes.domain.script import MeetingScript
from minutes.evals.cost_cli import cost_lines
from minutes.evals.job_cost import GroupSampler, JobCost, MeasuredJob
from minutes.evals.transcription import score
from minutes.ports.process_memory import ProcessMemory
from minutes.ports.transcriber import TranscriptionError
from test_eval_transcription import PERFECT, timed

GB = 10**9


def process(pid: int, footprint: float, highest: float = 0, neural: float = 0) -> ProcessMemory:
    return ProcessMemory(
        pid,
        f"p{pid}",
        int(footprint * GB),
        int(max(highest, footprint) * GB),
        int(neural * GB),
    )


def sampled(*readings: list[ProcessMemory], times: list[float] | None = None) -> JobCost:
    left = iter(readings)
    clock = iter(times or [float(i) for i in range(len(readings) + 1)])
    sampler = GroupSampler(lambda _: next(left), clock=lambda: next(clock))
    for _ in readings:
        sampler.sample(1)
    return sampler.cost(9.0)


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def test_the_peak_adds_up_processes_of_the_same_moment_only() -> None:
    cost = sampled(
        [process(1, 1.0)],
        [process(1, 0.2), process(2, 1.0), process(3, 0.5)],
        [process(3, 1.5)],
    )
    assert cost.peak == 1.7 * GB  # not 1.0 + 1.0 + 1.5, which never were there together
    assert cost.peak_at == 2.0
    assert [p.pid for p in cost.at_peak] == [2, 3, 1]


def test_the_system_count_shows_a_peak_the_readings_missed(script: MeetingScript) -> None:
    fixture = score(timed(script), PERFECT, 9.0, 13.0)
    missed = sampled([process(1, 1.0)], [process(1, 0.5, highest=2.6)])
    assert missed.peak == 1.0 * GB and missed.largest_process == 2.6 * GB
    assert "missed the peak" in cost_lines(missed, fixture)[-1]
    assert not any("missed" in line for line in cost_lines(sampled([process(1, 1.0)]), fixture))


def test_neural_memory_is_apart_and_gaps_are_kept() -> None:
    cost = sampled([process(1, 1.0, neural=0.3)], [], [process(1, 1.0)], times=[0, 0.1, 0.2, 0.9])
    assert cost.peak == 1.0 * GB and cost.neural_peak == 0.3 * GB
    assert cost.samples == 2  # an empty group is not a reading
    assert cost.longest_gap == pytest.approx(0.7)


def test_the_job_gets_the_folder_and_keeps_the_audio(tmp_path: Path) -> None:
    code = "import os, sys; print(sys.argv[1:], os.environ['MINUTES_KEEP_AUDIO'], os.getpgrp())"
    seen: list[int] = []

    def read(pgid: int) -> list[ProcessMemory]:
        seen.append(pgid)
        return [process(pgid, 1.0)]

    job = MeasuredJob(python(code), read)
    job.transcribe(tmp_path, "pt")
    assert job.last is not None and job.last.seconds > 0
    group = seen[0]
    assert group != os.getpgrp()
    expected = f"{[str(tmp_path.resolve()), 'pt']} 1 {group}\n"
    assert (tmp_path / "process.log").read_text() == expected


def test_a_failed_job_raises_its_last_line_and_has_no_cost(tmp_path: Path) -> None:
    job = MeasuredJob(python("print('STATUS x'); print('no model'); exit(1)"), lambda p: [])
    with pytest.raises(TranscriptionError, match="^no model$"):
        job.transcribe(tmp_path, "pt")
    assert job.last is None


def test_a_job_whose_memory_was_not_read_has_no_cost(tmp_path: Path) -> None:
    def broken(_: int) -> list[ProcessMemory]:
        raise OSError("denied")

    with pytest.raises(TranscriptionError, match="could not be read: denied"):
        MeasuredJob(python("pass"), broken).transcribe(tmp_path, "pt")
    with pytest.raises(TranscriptionError, match="never read"):
        MeasuredJob(python("pass"), lambda _: []).transcribe(tmp_path, "pt")


def test_an_interrupted_eval_stops_the_job(tmp_path: Path) -> None:
    group: list[int] = []

    def read(pgid: int) -> list[ProcessMemory]:
        if not group:
            group.append(pgid)
            main = threading.main_thread().ident
            assert main is not None
            signal.pthread_kill(main, signal.SIGINT)
        return [process(pgid, 1.0)]

    with pytest.raises(KeyboardInterrupt):
        MeasuredJob(python("import time; time.sleep(60)"), read).transcribe(tmp_path, "pt")
    with pytest.raises(ProcessLookupError):
        os.killpg(group[0], 0)


@pytest.mark.skipif(sys.platform != "darwin", reason="reads macOS's own counters")
def test_the_footprint_of_a_real_process_follows_what_it_allocates() -> None:
    size = 200_000_000
    code = f"b = bytearray(b'x') * {size}; print('ready', flush=True); input()"
    child = subprocess.Popen(
        python(code), stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True
    )
    try:
        assert child.stdout is not None
        child.stdout.readline()
        time.sleep(0.1)
        (found,) = macos_footprint.group_memory(child.pid)
        assert found.pid == child.pid
        assert size <= found.footprint <= size + 100_000_000
        assert found.highest_footprint >= found.footprint
    finally:
        child.kill()
        child.wait()


def test_the_counters_are_where_the_system_writes_them() -> None:
    # struct rusage_info_v6 of <sys/resource.h>: 16 bytes of uuid, then 8 per counter.
    fields = macos_footprint._RusageInfoV6
    assert fields.phys_footprint.offset == 16 + 7 * 8
    assert fields.lifetime_max_phys_footprint.offset == 16 + 28 * 8
    assert fields.neural_footprint.offset == 16 + 44 * 8
    assert ctypes.sizeof(fields) >= 16 + 59 * 8
