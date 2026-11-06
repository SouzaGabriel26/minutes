"""Fixes the header of WAV files the app never closed.

AVAudioFile writes the data size into the header only when the file is closed.
If the app crashes or the Mac shuts down mid-recording, the open file keeps all
its audio but declares 0 frames, so every reader sees it as empty. Since the
data chunk is the last one in these files, its real size is the rest of the
file.

A file cut inside its header has no audio to recover; it is renamed to
*.wav.broken so the rest of the meeting can still be transcribed.

Usage: repair_wav.py <meeting-folder>
"""

import struct
import sys
from pathlib import Path


def data_chunk(f, file_size):
    """(offset of the data chunk's size field, its declared size), or None."""
    f.seek(12)  # after "RIFF" <size> "WAVE"
    while f.tell() + 8 <= file_size:
        chunk_id, size = struct.unpack("<4sI", f.read(8))
        if chunk_id == b"data":
            return f.tell() - 4, size
        f.seek(size + (size & 1), 1)
    return None


def repair(path):
    """"repaired", "broken" (no WAV header to fix: nothing recoverable) or None."""
    file_size = path.stat().st_size
    with open(path, "r+b") as f:
        if f.read(4) != b"RIFF" or f.seek(8) != 8 or f.read(4) != b"WAVE":
            return "broken"
        found = data_chunk(f, file_size)
        if found is None:
            return "broken"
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
        return "repaired"


def main(meeting):
    for path in sorted(Path(meeting, "audio").glob("*.wav")):
        result = repair(path)
        if result == "repaired":
            print(f"{path.name}: repaired header of a file left open by a crash", flush=True)
        elif result == "broken":
            # Power loss right after a new file was created can leave it empty or
            # cut inside its header. Every WAV reader fails on it, so set it aside
            # (the *.wav globs skip it) instead of failing every transcription.
            path.rename(path.with_name(path.name + ".broken"))
            print(f"{path.name}: no readable audio (cut inside its header), set aside as .broken", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
