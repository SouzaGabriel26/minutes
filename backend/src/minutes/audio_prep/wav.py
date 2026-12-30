"""The app's chunk files: 16 kHz mono 16-bit PCM WAV, read and written with `wave`.

Echo removal reads only the stretch of each file it needs, so memory stays flat
however long the meeting is."""

import struct
import wave
from array import array
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO

RATE = 16_000  # what the app records and Whisper expects


def ms_to_samples(ms: int) -> int:
    return ms * RATE // 1000


def frame_count(path: Path) -> int:
    with wave.open(str(path)) as w:
        return w.getnframes()


def read_samples(path: Path, start: int = 0, length: int | None = None) -> array:
    """`length` samples (all by default) from `start`, without reading the rest.
    Raises ValueError for anything but 16 kHz mono 16-bit."""
    with wave.open(str(path)) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (RATE, 1, 2):
            raise ValueError(f"{path.name}: not 16 kHz mono 16-bit")
        w.setpos(start)
        samples = array("h")
        samples.frombytes(w.readframes(w.getnframes() - start if length is None else length))
        return samples


def write_samples(path: Path, samples: array) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.tobytes())


class HeaderRepair(StrEnum):
    REPAIRED = "repaired"
    # No WAV header to fix (empty, or cut inside it): nothing to recover.
    BROKEN = "broken"


def is_closed(path: Path) -> bool:
    """Whether the app finished writing the file: its header states the size it has,
    which AVAudioFile writes only on closing it. Only reads: the file may be recording."""
    file_size = path.stat().st_size
    with open(path, "rb") as f:
        if f.read(4) != b"RIFF" or f.seek(8) != 8 or f.read(4) != b"WAVE":
            return False
        found = _data_chunk(f, file_size)
    return found is not None and found[1] == file_size - (found[0] + 4)


def repair_header(path: Path) -> HeaderRepair | None:
    """Fix, in place, the sizes of a WAV the app never closed; None if already right.

    AVAudioFile writes the data size into the header only when the file is
    closed. If the app crashes or the Mac shuts down mid-recording, the open file
    keeps all its audio but declares 0 frames, so every reader sees it as empty.
    Since the data chunk is the last one in these files, its real size is the
    rest of the file."""
    file_size = path.stat().st_size
    with open(path, "r+b") as f:
        if f.read(4) != b"RIFF" or f.seek(8) != 8 or f.read(4) != b"WAVE":
            return HeaderRepair.BROKEN
        found = _data_chunk(f, file_size)
        if found is None:
            return HeaderRepair.BROKEN
        size_field, declared = found
        actual = file_size - (size_field + 4)
        actual -= actual % 2  # 16-bit samples
        if declared == actual:
            return None
        # RIFF size first: the data size is what the check above compares, so a
        # run stopped between the two writes is finished by the next one.
        f.seek(4)
        f.write(struct.pack("<I", size_field + 4 + actual - 8))
        f.seek(size_field)
        f.write(struct.pack("<I", actual))
        return HeaderRepair.REPAIRED


def _data_chunk(f: BinaryIO, file_size: int) -> tuple[int, int] | None:
    """(offset of the data chunk's size field, its declared size), or None."""
    f.seek(12)  # after "RIFF" <size> "WAVE"
    while f.tell() + 8 <= file_size:
        chunk_id, size = struct.unpack("<4sI", f.read(8))
        if chunk_id == b"data":
            return f.tell() - 4, size
        f.seek(size + (size & 1), 1)
    return None
