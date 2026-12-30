"""Echo removal: the pure measurements on synthetic signals, and the stage's
decisions and cancel safety with fake cancellers (no speexdsp needed)."""

import random
from array import array
from pathlib import Path

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.audio_prep.echo import (
    EchoDecision,
    _SystemChunk,
    echo_reduction_db,
    estimate_delay,
    reference_for,
    remove_echo,
)
from minutes.audio_prep.stage import prepare_audio
from minutes.audio_prep.wav import RATE, HeaderRepair, read_samples, write_samples
from minutes.domain.audio import AudioChunk, Channel

ME0 = AudioChunk(Channel.ME, 0)


def bursts(seconds: float, seed: int, amp: float = 3000) -> array:
    """Speech-like noise: bursts of 0.3-2 s separated by 0.2-1.5 s of silence."""
    rnd = random.Random(seed)
    out = array("h", bytes(2 * int(seconds * RATE)))
    t = 0
    while t < len(out):
        on, off = rnd.randint(RATE * 3 // 10, 2 * RATE), rnd.randint(RATE // 5, RATE * 3 // 2)
        for i in range(t, min(t + on, len(out))):
            out[i] = int(rnd.gauss(0, amp))
        t += on + off
    return out


def delayed(samples: array, delay: int, gain: float) -> array:
    return array("h", bytes(2 * delay)) + array("h", (int(gain * s) for s in samples[:-delay]))


def mixed(a: array, b: array) -> array:
    return array("h", (max(-32768, min(32767, x + y)) for x, y in zip(a, b, strict=True)))


# --- measurements ---


def test_estimate_delay_finds_the_echo_lag() -> None:
    them = bursts(25, seed=1)
    mic = delayed(them, RATE * 80 // 1000, 0.3)
    assert estimate_delay(mic, them) == RATE * 80 // 1000


def test_estimate_delay_needs_twenty_seconds() -> None:
    them = bursts(19, seed=1)
    assert estimate_delay(delayed(them, 1280, 0.3), them) is None


def test_echo_reduction_is_the_median_over_audible_echo_frames() -> None:
    them = bursts(10, seed=1)
    mic = array("h", (int(0.3 * s) for s in them))
    quieter = array("h", (s // 10 for s in mic))  # 20 dB less
    assert echo_reduction_db(mic, quieter, them) == pytest.approx(20, abs=0.5)
    assert echo_reduction_db(mic, mic, them) < 0.1


def test_echo_reduction_ignores_a_silent_headset_mic() -> None:
    them = bursts(10, seed=1)
    silent = array("h", bytes(len(them) * 2))
    assert echo_reduction_db(silent, silent, them) == 0.0


def test_reference_for_stitches_system_chunks_with_silence_between(tmp_path: Path) -> None:
    write_samples(tmp_path / "a.wav", array("h", [1] * 10))
    write_samples(tmp_path / "b.wav", array("h", [2] * 10))
    system = [_SystemChunk(0, 10, tmp_path / "a.wav"), _SystemChunk(15, 10, tmp_path / "b.wav")]
    assert reference_for(5, 15, system).tolist() == [1] * 5 + [0] * 5 + [2] * 5
    assert reference_for(-3, 4, system).tolist() == [0, 0, 0, 1]


# --- the stage ---


class Canceller:
    """Removes the echo perfectly (silence) or nothing, and records each call."""

    def __init__(self, *, removes: bool, fail_on_residual: bool = False) -> None:
        self.removes = removes
        self.fail_on_residual = fail_on_residual
        self.calls: list[tuple[int, bool]] = []
        self.mics: list[array] = []

    def cancel(self, mic: array, reference: array, *, suppress_residual: bool) -> array:
        assert len(mic) == len(reference)
        self.calls.append((len(mic), suppress_residual))
        self.mics.append(mic)
        if suppress_residual and self.fail_on_residual:
            raise KeyboardInterrupt  # Cancel arriving mid-stage
        if not self.removes:
            return array("h", mic)
        # Keep a quiet floor so the result is distinguishable from silence.
        return array("h", [7] * len(mic))


def meeting(tmp_path: Path, chunks: dict[str, array]) -> LocalFolderRepository:
    folder = tmp_path / "m"
    (folder / "audio").mkdir(parents=True)
    meta = '{"title": "t", "startedAt": "2026-11-05T17:00:00Z", "language": "en"}'
    (folder / "meta.json").write_text(meta, encoding="utf-8")
    for name, samples in chunks.items():
        write_samples(folder / "audio" / name, samples)
    return LocalFolderRepository(tmp_path)


@pytest.fixture(scope="module")
def leaky() -> tuple[array, array]:
    """40 s of remote speech and a mic that hears it 80 ms late at 0.3 gain."""
    them = bursts(40, seed=1)
    noise = random.Random(2)
    floor = array("h", (int(noise.gauss(0, 30)) for _ in range(len(them))))
    return them, mixed(delayed(them, 1280, 0.3), floor)


def test_replaces_a_chunk_with_echo_and_keeps_the_recording(
    tmp_path: Path, leaky: tuple[array, array]
) -> None:
    them, mic = leaky
    repo = meeting(tmp_path, {"them.0.wav": them, "me.0.wav": mic})
    log: list[str] = []
    canceller = Canceller(removes=True)

    assert remove_echo(repo, "m", canceller, log.append) == {ME0: EchoDecision.REMOVED}

    audio = tmp_path / "m" / "audio"
    assert read_samples(audio / "original" / "me.0.wav") == mic
    assert read_samples(audio / "me.0.wav") == array("h", [7] * len(mic))
    # Decided with the linear canceller, written with residual suppression.
    assert canceller.calls == [(len(mic), False), (len(mic), True)]
    assert log[0].startswith("me.0.wav: removed echo (") and log[0].endswith("delay 80 ms)")
    assert sorted(p.name for p in audio.rglob("*")) == [
        "me.0.wav",
        "me.0.wav",
        "original",
        "them.0.wav",
    ]


def test_a_rerun_starts_from_the_kept_recording(tmp_path: Path, leaky: tuple[array, array]) -> None:
    them, mic = leaky
    repo = meeting(tmp_path, {"them.0.wav": them, "me.0.wav": mic})
    remove_echo(repo, "m", Canceller(removes=True), print)
    # This time nothing is found: the recording goes back in place.
    log: list[str] = []
    assert remove_echo(repo, "m", Canceller(removes=False), log.append) == {ME0: EchoDecision.KEPT}
    audio = tmp_path / "m" / "audio"
    assert read_samples(audio / "me.0.wav") == mic
    assert not (audio / "original" / "me.0.wav").exists()
    assert log == ["me.0.wav: no echo found (-0.0 dB), kept original"]


def test_a_headset_chunk_is_left_untouched(tmp_path: Path, leaky: tuple[array, array]) -> None:
    them, _ = leaky
    mic = bursts(40, seed=5)  # the user talking, no echo
    repo = meeting(tmp_path, {"them.0.wav": them, "me.0.wav": mic})
    before = (tmp_path / "m" / "audio" / "me.0.wav").read_bytes()
    assert remove_echo(repo, "m", Canceller(removes=False), print) == {ME0: EchoDecision.KEPT}
    assert (tmp_path / "m" / "audio" / "me.0.wav").read_bytes() == before
    assert not (tmp_path / "m" / "audio" / "original").exists()


def test_cancel_mid_stage_leaves_whole_files_and_a_rerun_finishes(
    tmp_path: Path, leaky: tuple[array, array]
) -> None:
    them, mic = leaky
    repo = meeting(tmp_path, {"them.0.wav": them, "me.0.wav": mic})
    audio = tmp_path / "m" / "audio"
    with pytest.raises(KeyboardInterrupt):
        remove_echo(repo, "m", Canceller(removes=True, fail_on_residual=True), print)
    # Stopped after the recording was kept, before the chunk was replaced.
    assert read_samples(audio / "me.0.wav") == mic
    assert read_samples(audio / "original" / "me.0.wav") == mic
    # A kill during a write leaves a temp behind; the next run removes it.
    (audio / ".me.0.wav.tmp").write_bytes(b"partial")
    (audio / "original" / ".me.0.wav.tmp").write_bytes(b"partial")

    assert remove_echo(repo, "m", Canceller(removes=True), print) == {ME0: EchoDecision.REMOVED}
    assert read_samples(audio / "original" / "me.0.wav") == mic
    assert not list(audio.rglob(".*.tmp"))


def test_short_chunks_reuse_the_last_delay_or_stay_as_recorded(
    tmp_path: Path, leaky: tuple[array, array]
) -> None:
    them, mic = leaky
    chunks = {
        "them.0.wav": them,
        "me.0.wav": mic[: 2 * RATE],  # under MIN_ECHO_FRAMES: never checked
        "me.2000.wav": mic[2 * RATE : 24 * RATE],
        "me.24000.wav": mic[24 * RATE : 36 * RATE],  # enough to confirm echo, too little to time it
    }
    repo = meeting(tmp_path, chunks)
    log: list[str] = []
    decisions = remove_echo(repo, "m", Canceller(removes=True), log.append)
    assert decisions == {
        AudioChunk(Channel.ME, 0): EchoDecision.TOO_SHORT,
        AudioChunk(Channel.ME, 2000): EchoDecision.REMOVED,
        AudioChunk(Channel.ME, 24000): EchoDecision.REMOVED,
    }
    assert log[0] == "me.0.wav: too short to check for echo"
    assert log[2].endswith("delay 80 ms)")  # the delay measured on me.2000.wav


def test_warms_up_on_the_previous_contiguous_chunk(
    tmp_path: Path, leaky: tuple[array, array]
) -> None:
    them, mic = leaky
    # Split like the app does every ~5 minutes.
    chunks = {
        "them.0.wav": them,
        "me.0.wav": mic[: 25 * RATE],
        "me.25000.wav": mic[25 * RATE : 40 * RATE],
    }
    repo = meeting(tmp_path, chunks)
    canceller = Canceller(removes=True)
    remove_echo(repo, "m", canceller, print)
    # The second chunk (15 s) is fed the last 10 s of the first one first, read
    # from original/ since the first chunk was just replaced.
    assert [n for n, _ in canceller.calls] == [25 * RATE] * 4
    assert canceller.mics[2] == mic[15 * RATE : 40 * RATE]


def test_no_warm_up_across_a_gap(tmp_path: Path, leaky: tuple[array, array]) -> None:
    them, mic = leaky
    chunks = {"them.0.wav": them, "me.0.wav": mic[: 25 * RATE], "me.25100.wav": mic[: 14 * RATE]}
    canceller = Canceller(removes=True)
    remove_echo(meeting(tmp_path, chunks), "m", canceller, print)
    assert canceller.calls[2] == (14 * RATE, False)  # the chunk alone


def test_without_speexdsp_nothing_changes(tmp_path: Path, leaky: tuple[array, array]) -> None:
    them, mic = leaky
    repo = meeting(tmp_path, {"them.0.wav": them, "me.0.wav": mic})
    log: list[str] = []
    assert remove_echo(repo, "m", None, log.append) == {}
    assert log == ["speexdsp not installed, skipping echo removal (run setup.sh)"]


def test_a_meeting_without_both_channels_is_skipped(tmp_path: Path) -> None:
    repo = meeting(tmp_path, {"me.0.wav": bursts(1, seed=1)})
    assert remove_echo(repo, "m", Canceller(removes=True), print) == {}


def test_prepare_audio_repairs_before_removing_echo(
    tmp_path: Path, leaky: tuple[array, array]
) -> None:
    them, mic = leaky
    repo = meeting(tmp_path, {"them.0.wav": them, "me.0.wav": mic})
    (tmp_path / "m" / "audio" / "them.40000.wav").write_bytes(b"RIFF")
    log: list[str] = []
    done = prepare_audio(repo, "m", Canceller(removes=True), log.append)
    assert done.repaired == {AudioChunk(Channel.THEM, 40000): HeaderRepair.BROKEN}
    assert done.echo == {ME0: EchoDecision.REMOVED}
    assert log[0].startswith("them.40000.wav: no readable audio")
    assert log[1] == "STATUS Removing speaker echo"
    assert log[2].startswith("me.0.wav: removed echo")


def test_a_file_at_a_time_ends_like_all_at_once(tmp_path: Path, leaky: tuple[array, array]) -> None:
    """The second file is too short to measure the delay, and continues the first."""
    them, mic = leaky
    cut = 28 * RATE
    chunks = {"them.0.wav": them, "me.0.wav": mic[:cut], "me.28000.wav": mic[cut:]}
    at_once, whole = Canceller(removes=True), []
    remove_echo(meeting(tmp_path / "whole", chunks), "m", at_once, whole.append)
    assert whole[1].endswith("delay 80 ms)")

    repo = meeting(tmp_path / "parts", chunks)
    parts, log = Canceller(removes=True), []
    first, second = ME0, AudioChunk(Channel.ME, 28_000)
    prepared: dict[AudioChunk, int | None] = {}
    system = AudioChunk(Channel.THEM, 0)
    remove_echo(repo, "m", parts, log.append, [first, system], prepared)
    assert prepared == {first: 1280}
    remove_echo(repo, "m", parts, log.append, prepared=prepared)
    assert prepared == {first: 1280, second: 1280}
    assert log == whole
    assert (parts.calls, parts.mics) == (at_once.calls, at_once.mics)
