"""Recovers the audio of chunks a crash left open. Ported from `scripts/repair_wav.py`."""

from collections.abc import Callable

from minutes.audio_prep.wav import HeaderRepair, repair_header
from minutes.domain.audio import AudioChunk
from minutes.ports.repository import MeetingId, MeetingRepository


def repair_audio(
    repo: MeetingRepository, meeting_id: MeetingId, log: Callable[[str], None]
) -> dict[AudioChunk, HeaderRepair]:
    """Fixes every chunk's header in place and sets aside the ones with nothing to
    recover; returns what it did to each chunk it changed."""
    done: dict[AudioChunk, HeaderRepair] = {}
    for chunk in repo.audio_chunks(meeting_id):
        path = repo.audio_path(meeting_id, chunk)
        result = repair_header(path)
        if result is HeaderRepair.REPAIRED:
            log(f"{path.name}: repaired header of a file left open by a crash")
        elif result is HeaderRepair.BROKEN:
            # Power loss right after a new file was created can leave it empty or
            # cut inside its header. Every WAV reader fails on it, so set it aside
            # (the *.wav globs skip it) instead of failing every transcription.
            repo.set_aside_broken_audio(meeting_id, chunk)
            log(f"{path.name}: no readable audio (cut inside its header), set aside as .broken")
        if result is not None:
            done[chunk] = result
    return done
