"""`minutes transcribe <folder> [language]`: the transcription job the app runs
(ported from `scripts/transcribe.sh`, since removed), with the same arguments and
contract (docs/contracts.md):
`STATUS <text>` lines on stdout, a non-zero exit with the error on the last
output line, audio deleted last unless `MINUTES_KEEP_AUDIO=1`, and the folder
consistent when the job's process group gets SIGTERM at any point.

`minutes transcribe-ahead` does part of that job during the recording (`ahead.py`).
"""

import os
import signal
import sys
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.ffmpeg import FFmpeg
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.speech_cli import SpeechCLI
from minutes.adapters.speexdsp import load_speexdsp
from minutes.adapters.whisper_cpp import WhisperCpp
from minutes.audio_prep.stage import print_flushed
from minutes.formats.audio_names import chunk_stem
from minutes.ports.repository import MeetingId, MeetingNotFoundError
from minutes.ports.transcriber import TranscriptionError
from minutes.transcription.ahead import transcribe_next
from minutes.transcription.pipeline import Engines, transcribe_meeting

Folder = Annotated[Path, typer.Argument(help="The meeting folder (holds meta.json).")]
Language = Annotated[
    str, typer.Argument(help="auto, pt or en, as in meta.json.", show_default=True)
]


def transcribe(folder: Folder, language: Language = "auto") -> None:
    """Transcribe a recorded meeting locally: audio/*.wav into transcript.md."""
    keep_audio = os.environ.get("MINUTES_KEEP_AUDIO", "0") == "1"
    with _job(folder) as (repo, meeting_id, engines):
        transcribe_meeting(repo, meeting_id, language, engines, keep_audio=keep_audio)


def transcribe_ahead(folder: Folder, language: Language = "auto") -> None:
    """During a recording: transcribe the oldest 5-minute file that is finished, if there is
    one, so `transcribe` has less to do. The last line is `AHEAD <file>` or `AHEAD none`."""
    with _job(folder) as (repo, meeting_id, engines):
        chunk = transcribe_next(repo, meeting_id, language, engines, print_flushed)
        print_flushed(f"AHEAD {f'{chunk_stem(chunk)}.wav' if chunk else 'none'}")


@contextmanager
def _job(folder: Path) -> Iterator[tuple[LocalFolderRepository, MeetingId, Engines]]:
    """What both commands need, and how they fail."""
    # Cancel sends SIGTERM to the job's process group. SystemExit unwinds the
    # stack, so temp folders are removed and no write is left half done.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    folder = folder.resolve()
    try:
        converter, recognizer = FFmpeg(), WhisperCpp()
        # Before touching anything, like transcribe.sh.
        converter.check_installed()
        recognizer.check_installed()
        engines = Engines(converter, load_speexdsp(), recognizer, SpeechCLI())
        yield LocalFolderRepository(folder.parent), folder.name, engines
    except MeetingNotFoundError:
        _fail(f"{folder} is not a meeting folder (no meta.json)")
    except (TranscriptionError, ValueError, OSError, EOFError, wave.Error) as e:
        _fail(str(e))


def _fail(message: str) -> None:
    # The app shows the last output line as the error, so it gets the whole message
    # on one line. Pydantic's errors span several lines and end with a docs URL.
    lines = [line.strip() for line in message.splitlines()]
    typer.echo(" ".join(line for line in lines if line and not line.startswith("For further")))
    raise typer.Exit(1)
