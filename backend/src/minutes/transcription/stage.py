"""The speech-to-text stage of `minutes transcribe`: every audio chunk of a
meeting through a `ChunkTranscriber`, saved as `audio/<stem>.json` for the merge.
Same `STATUS` and log lines as `scripts/transcribe.py`."""

from minutes.audio_prep.stage import print_flushed
from minutes.formats.audio_names import chunk_stem
from minutes.ports.chunk_transcriber import ChunkAudio, ChunkTranscriber, Log, TranscribedChunk
from minutes.ports.repository import MeetingId, MeetingRepository
from minutes.ports.transcriber import TranscriptionError


def transcribe_audio(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    transcriber: ChunkTranscriber,
    language: str,
    log: Log = print_flushed,
) -> list[TranscribedChunk]:
    """Nothing is saved until every chunk is transcribed, and each file is written
    atomically, so a run cancelled at any point leaves the previous `.json` files
    (or none) and a second run starts over."""
    chunks = repo.audio_chunks(meeting_id)
    if not chunks:
        raise TranscriptionError("No audio found in audio/")
    audio = [ChunkAudio(c, repo.audio_path(meeting_id, c)) for c in chunks]
    results = transcriber.transcribe(audio, language, log)
    for result in results:
        repo.save_chunk_transcript(meeting_id, result.chunk, result.transcript)
        log(
            f"{chunk_stem(result.chunk)}.wav: {result.speech_clips} speech clips, "
            f"{len(result.transcript.segments)} segments, language {result.transcript.language}"
        )
    return results
