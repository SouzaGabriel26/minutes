"""`minutes transcribe <folder> [language]`: the transcription job the app runs
(ported from `scripts/transcribe.sh`, since removed), with the same arguments and
contract (docs/contracts.md):
`STATUS <text>` lines on stdout, a non-zero exit with the error on the last
output line, audio deleted last unless `MINUTES_KEEP_AUDIO=1`, and the folder
consistent when the job's process group gets SIGTERM at any point.
"""

import os
import signal
import sys
import wave
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.ffmpeg import FFmpeg
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.speech_cli import SpeechCLI
from minutes.adapters.speexdsp import load_speexdsp
from minutes.adapters.whisper_cpp import WhisperCpp
from minutes.ports.repository import MeetingNotFoundError
from minutes.ports.transcriber import TranscriptionError
from minutes.transcription.pipeline import Engines, transcribe_meeting


def transcribe(
    folder: Annotated[Path, typer.Argument(help="The meeting folder (holds meta.json).")],
    language: Annotated[
        str, typer.Argument(help="auto, pt or en, as in meta.json.", show_default=True)
    ] = "auto",
) -> None:
    """Transcribe a recorded meeting locally: audio/*.wav into transcript.md."""
    # Cancel sends SIGTERM to the job's process group. SystemExit unwinds the
    # stack, so temp folders are removed and no write is left half done.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    folder = folder.resolve()
    try:
        converter, recognizer = FFmpeg(), WhisperCpp()
        # Before touching anything, like transcribe.sh.
        converter.check_installed()
        recognizer.check_installed()
        transcribe_meeting(
            LocalFolderRepository(folder.parent),
            folder.name,
            language,
            Engines(converter, load_speexdsp(), recognizer, SpeechCLI()),
            keep_audio=os.environ.get("MINUTES_KEEP_AUDIO", "0") == "1",
        )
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
