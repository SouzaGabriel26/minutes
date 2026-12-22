"""The `Transcriber` of `minutes eval transcription` and `minutes run`: the
pipeline, `minutes transcribe`'s `transcribe_meeting`, run in-process.

Audio is always kept, as with `MINUTES_KEEP_AUDIO=1`, so a fixture's work copy
can be scored and inspected afterwards."""

import wave
from collections.abc import Callable
from pathlib import Path

from minutes.adapters.ffmpeg import FFmpeg
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.speech_cli import SpeechCLI
from minutes.adapters.speexdsp import load_speexdsp
from minutes.ports.audio_converter import AudioConverter
from minutes.ports.chunk_transcriber import ChunkTranscriber
from minutes.ports.echo_canceller import EchoCanceller
from minutes.ports.transcriber import TranscriptionError
from minutes.ports.voice_engine import VoiceEngine
from minutes.transcription.pipeline import Engines, transcribe_meeting


class PortedPipeline:
    """Implements `minutes.ports.transcriber.Transcriber`."""

    def __init__(
        self,
        recognizer: ChunkTranscriber,
        voices: VoiceEngine | None = None,  # default: `SpeechCLI()`
        converter: AudioConverter | None = None,  # default: `FFmpeg()`
        canceller: Callable[[], EchoCanceller | None] = load_speexdsp,
        log: Callable[[str], None] = lambda _: None,
        *,
        separate_voices: bool = True,  # False: one "Them", to measure what voices are worth
        check_voices: bool = True,  # False: no second look at each line's voice
    ) -> None:
        self._recognizer = recognizer
        self._voices = voices or SpeechCLI()
        self._converter = converter or FFmpeg()
        self._canceller = canceller
        self._log = log
        self._separate_voices = separate_voices
        self._check_voices = check_voices

    def transcribe(self, folder: Path, language: str) -> None:
        folder = folder.resolve()
        voices = self._voices if self._separate_voices else None
        engines = Engines(
            self._converter, self._canceller(), self._recognizer, voices, self._check_voices
        )
        try:
            transcribe_meeting(
                LocalFolderRepository(folder.parent),
                folder.name,
                language,
                engines,
                keep_audio=True,
                log=self._log,
            )
        except (OSError, ValueError, EOFError, wave.Error) as e:
            # A WAV no reader can open, among others: reported per fixture, no traceback.
            raise TranscriptionError(f"{folder.name}: {e}") from e
