"""Audio file names: `<me|them>.<offset-ms>.<wav|json>`."""

import re

from minutes.domain.audio import AudioChunk, Channel

# ASCII digits only (`\d` also matches e.g. Arabic-Indic digits) and no leading zeros, so
# `chunk_stem` reproduces the real stem. Only finished files: `them.5000.wav.broken`
# has a third suffix and must not match.
_FILENAME = re.compile(r"(me|them)\.(0|[1-9][0-9]*)\.(wav|json)")


def chunk_stem(chunk: AudioChunk) -> str:
    return f"{chunk.channel.value}.{chunk.offset_ms}"


def parse_chunk_filename(name: str) -> AudioChunk:
    """`them.5000.wav` or `me.0.json` -> AudioChunk. Anything else raises ValueError."""
    match = _FILENAME.fullmatch(name)
    if match is None:
        raise ValueError(f"not an audio chunk file name: {name!r}")
    return AudioChunk(Channel(match.group(1)), int(match.group(2)))


def chunk_sort_key(chunk: AudioChunk) -> tuple[str, int]:
    """Sort by channel, then numeric offset: sorting names as text puts
    `them.95000` before `them.5000`. Mirrors transcribe.py."""
    return (chunk.channel.value, chunk.offset_ms)
