"""The audio preparation stage of `minutes transcribe`: repair, then echo removal.
Same order, log lines and `STATUS` line as `scripts/transcribe.sh`."""

from collections.abc import Callable, MutableMapping
from dataclasses import dataclass

from minutes.audio_prep.echo import EchoDecision, remove_echo
from minutes.audio_prep.repair import repair_audio
from minutes.audio_prep.wav import HeaderRepair
from minutes.domain.audio import AudioChunk
from minutes.ports.echo_canceller import EchoCanceller
from minutes.ports.repository import MeetingId, MeetingRepository


@dataclass(frozen=True, slots=True)
class Preparation:
    repaired: dict[AudioChunk, HeaderRepair]
    echo: dict[AudioChunk, EchoDecision]


def print_flushed(line: str) -> None:
    # Flushed so the app sees each line (and STATUS) as it happens, not at exit.
    print(line, flush=True)


def prepare_audio(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    canceller: EchoCanceller | None,
    log: Callable[[str], None] = print_flushed,
    prepared: MutableMapping[AudioChunk, int | None] | None = None,
) -> Preparation:
    """Runs on a meeting at any state: every step is safe to re-run, and a run
    cancelled at any point leaves only whole files behind. `prepared` has the mic files
    cleaned during the recording (`remove_echo`)."""
    # A crash mid-recording leaves the open file declaring 0 frames; recover its audio.
    repaired = repair_audio(repo, meeting_id, log)
    # Without headphones the mic also hears the speakers; cancel that echo using
    # the system audio as reference. Headset recordings come through untouched.
    log("STATUS Removing speaker echo")
    echo = remove_echo(repo, meeting_id, canceller, log, prepared=prepared)
    return Preparation(repaired, echo)
