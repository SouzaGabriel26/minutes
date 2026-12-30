"""Many voice embeddings at once.

The engine starts one process per embedding, and most of its time is starting up and
loading the model, so a few side by side take far less time than one after the other.
Each embedding comes from its own file, so the results do not depend on how many run."""

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from minutes.ports.voice_engine import VoiceEngine
from minutes.voices.linking import normalized

# Processes at a time for files as short as a transcript line: together they take
# about 0.3 GB, and more would only wait for the same GPU.
EMBED_WORKERS = 3


def embed_each(
    engine: VoiceEngine,
    wavs: Sequence[Path],
    done: Callable[[int, tuple[float, ...] | Exception], None],
    failures: tuple[type[Exception], ...],
    workers: int,
) -> None:
    """Calls `done` in this thread, in order, with each file's embedding (unit length)
    or the one of `failures` it raised. Anything else, `VoiceEngineUnavailableError`
    or a cancel, stops the rest and is raised."""
    if not wavs:
        return
    pool = ThreadPoolExecutor(max_workers=min(workers, len(wavs)))
    try:
        futures = [pool.submit(engine.embed, wav) for wav in wavs]
        for i, future in enumerate(futures):
            result: tuple[float, ...] | Exception
            try:
                result = tuple(normalized(future.result()))
            except failures as error:
                result = error
            done(i, result)
    finally:
        # The ones not started yet never start; the few running end in under a second.
        pool.shutdown(cancel_futures=True)
