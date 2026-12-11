"""`PortedPipeline`, the eval's door to `minutes transcribe`'s job."""

from pathlib import Path

import pytest

from minutes.evals.ported_pipeline import PortedPipeline
from minutes.ports.transcriber import Transcriber, TranscriptionError
from test_transcription_pipeline import Converter, Voices, Words, meeting


def test_the_eval_door_keeps_the_audio(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    words = Words()
    p: Transcriber = PortedPipeline(words, Voices(), Converter(), canceller=lambda: None)
    p.transcribe(folder, "en")
    assert words.language == "en"
    assert (folder / "transcript.md").exists()
    assert (folder / "audio" / "me.0.wav").exists()


def test_a_failed_stage_is_a_transcription_error(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    for wav in (folder / "audio").glob("*.wav"):
        wav.unlink()
    with pytest.raises(TranscriptionError, match="No audio found"):
        PortedPipeline(Words(), Voices(), Converter(), canceller=lambda: None).transcribe(
            folder, "en"
        )
