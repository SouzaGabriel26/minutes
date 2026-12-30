"""`transcribe_meeting`, the job behind `minutes transcribe`, with fake engines."""

import json
import wave
from collections.abc import Sequence
from pathlib import Path

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.domain.audio import Channel
from minutes.domain.speakers import SpeakerName
from minutes.domain.transcript import ChunkTranscript, Segment
from minutes.domain.voices import LocalTurn
from minutes.formats.transcript_md import decode_transcript
from minutes.ports.chunk_transcriber import ChunkAudio, Log, TranscribedChunk
from minutes.ports.voice_engine import VoiceEngineUnavailableError
from minutes.transcription.pipeline import Engines, remote_attendees, transcribe_meeting

RATE = 16_000


def write_wav(path: Path, seconds: float = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(int(seconds * RATE) * 2))


class Words:
    """Says one line per chunk, or nothing with `silent`."""

    model = "fake"

    def __init__(self, silent: bool = False) -> None:
        self.silent = silent
        self.language = ""

    def transcribe(
        self, audio: Sequence[ChunkAudio], language: str, log: Log
    ) -> list[TranscribedChunk]:
        self.language = language
        results = []
        for item in audio:
            c = item.chunk
            text = " good morning" if c.channel == Channel.ME else f" hi {c.offset_ms}"
            segments = (
                () if self.silent else (Segment(c.channel, c.offset_ms, c.offset_ms + 900, text),)
            )
            clips = tuple((0, 900) for _ in segments)
            results.append(TranscribedChunk(c, ChunkTranscript("en", segments), clips))
        return results


class Voices:
    """One remote speaker per chunk; `fail` raises instead."""

    def __init__(self, installed: bool = True, fail: Exception | None = None) -> None:
        self.installed = installed
        self.fail = fail

    def available(self) -> bool:
        return self.installed

    def diarize(self, wav: Path) -> list[LocalTurn]:
        if self.fail:
            raise self.fail
        return [LocalTurn(0.0, 1.5, 0)]

    def embed(self, wav: Path) -> list[float]:
        raise AssertionError("1.5 s is too little speech for an embedding")


class Converter:
    def __init__(self) -> None:
        self.converted: list[str] = []

    def check_installed(self) -> None:
        pass

    def to_wav(self, source: Path, target: Path) -> None:
        self.converted.append(source.name)
        write_wav(target)


def meeting(root: Path) -> Path:
    folder = root / "case"
    write_wav(folder / "audio" / "me.0.wav")
    write_wav(folder / "audio" / "them.0.wav")
    meta = {"title": "case", "startedAt": "2026-12-01T10:00:00Z", "language": "en"}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def run(
    folder: Path,
    *,
    keep_audio: bool = False,
    words: Words | None = None,
    voices: Voices | None = None,
    converter: Converter | None = None,
) -> list[str]:
    lines: list[str] = []
    engines = Engines(converter or Converter(), None, words or Words(), voices or Voices())
    repo = LocalFolderRepository(folder.parent)
    transcribe_meeting(repo, folder.name, "auto", engines, keep_audio=keep_audio, log=lines.append)
    return lines


def test_writes_the_transcript_then_deletes_the_audio(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    write_wav(folder / "audio" / "original" / "me.0.wav")
    (folder / "audio" / "me.5000.wav.broken").write_bytes(b"")
    lines = run(folder)

    _, _, turns = decode_transcript((folder / "transcript.md").read_text(encoding="utf-8"))
    assert [t.text for t in turns] == ["good morning", "hi 0"]
    assert [line for line in lines if line.startswith("STATUS")] == [
        "STATUS Removing speaker echo",
        "STATUS Separating voices",
        "STATUS Separating voices (1/1)",
        "STATUS Merging transcript",
        "STATUS Deleting audio",
        "STATUS Done",
    ]
    # Whisper output and the voice turns stay; recordings and voiceprints go.
    left = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())
    assert left == [
        "audio/me.0.json",
        "audio/speakers/turns.json",
        "audio/them.0.json",
        "meta.json",
        "transcript.md",
    ]


def test_keep_audio_keeps_it(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    assert "STATUS Deleting audio" not in run(folder, keep_audio=True)
    assert (folder / "audio" / "me.0.wav").exists()
    assert (folder / "audio" / "speakers" / "them.0.json").exists()


def test_audio_stays_when_the_transcript_is_empty(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    lines = run(folder, words=Words(silent=True))
    assert "0 turns written to transcript.md" in lines
    assert "STATUS Deleting audio" not in lines
    assert (folder / "audio" / "me.0.wav").exists()


@pytest.mark.parametrize(
    "voices",
    [Voices(installed=False), Voices(fail=VoiceEngineUnavailableError("offline"))],
)
def test_without_voice_separation_the_other_side_is_them(tmp_path: Path, voices: Voices) -> None:
    folder = meeting(tmp_path)
    run(folder, voices=voices)
    text = (folder / "transcript.md").read_text(encoding="utf-8")
    assert "**[00:00:00] Them:** hi 0" in text


def test_voice_separation_turned_off_ignores_earlier_voice_turns(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    run(folder, keep_audio=True)  # leaves audio/speakers/turns.json behind
    lines: list[str] = []
    engines = Engines(Converter(), None, Words(), None)
    repo = LocalFolderRepository(folder.parent)
    transcribe_meeting(repo, folder.name, "auto", engines, keep_audio=True, log=lines.append)
    assert 'Voice separation off; the other side stays "Them"' in lines
    assert not any(line.startswith("STATUS Separating voices") for line in lines)
    text = (folder / "transcript.md").read_text(encoding="utf-8")
    assert "**[00:00:00] Them:** hi 0" in text


def test_a_broken_voice_separation_does_not_stop_the_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr("minutes.transcription.pipeline.separate_voices", explode)
    folder = meeting(tmp_path)
    lines = run(folder)
    i = lines.index('Voice separation failed; the other side stays "Them"')
    assert lines[i - 1] == "RuntimeError: bug"
    assert (folder / "transcript.md").exists()


def test_legacy_caf_recordings_are_converted_first(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    (folder / "audio" / "me.0.wav").unlink()
    (folder / "audio" / "me.0.caf").write_bytes(b"caf")
    converter = Converter()
    lines = run(folder, keep_audio=True, converter=converter)
    assert lines[0] == "STATUS Converting audio"
    assert converter.converted == ["me.0.caf"]
    assert not (folder / "audio" / "me.0.caf").exists()
    assert (folder / "audio" / "me.0.wav").exists()


def test_remote_attendees_come_from_meta_json(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    repo = LocalFolderRepository(folder.parent)
    assert remote_attendees(repo, folder.name) is None
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    meta["attendees"] = ["Ana", "Bruno", "Caio"]
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert remote_attendees(repo, folder.name) == 2
    meta["attendees"] = ["Ana"]
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert remote_attendees(repo, folder.name) == 1


def test_a_new_transcript_clears_the_speaker_names(tmp_path: Path) -> None:
    folder = meeting(tmp_path)
    repo = LocalFolderRepository(folder.parent)
    repo.save_speaker_names(folder.name, (SpeakerName("Them", "Bruno", "user", 1.0, True),))
    lines = run(folder, keep_audio=True)
    assert repo.load_speaker_names(folder.name) == ()
    assert any("Speaker names cleared" in line for line in lines)


def test_a_broken_voice_check_does_not_stop_the_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("minutes.transcription.pipeline.check_voices", explode)
    folder = meeting(tmp_path)
    lines = run(folder)
    assert "Voice check failed; the voices stay as separated" in lines
    assert (folder / "transcript.md").exists()

    engines = Engines(Converter(), None, Words(), Voices(), check_voices=False)
    folder = meeting(tmp_path / "off")
    lines = []
    repo = LocalFolderRepository(folder.parent)
    transcribe_meeting(repo, folder.name, "auto", engines, keep_audio=False, log=lines.append)
    assert not any("Voice check" in line for line in lines)
