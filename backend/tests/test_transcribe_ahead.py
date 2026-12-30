"""`minutes transcribe-ahead`: files transcribed during the recording leave less to do, and
the same transcript."""

import json
import struct
import subprocess
import wave
from array import array
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.domain.audio import AudioChunk, Channel
from minutes.transcription.ahead import closed_chunks, transcribe_next
from minutes.transcription.pipeline import Engines, transcribe_meeting
from test_echo import Canceller
from test_transcription_pipeline import Converter
from test_voices_stage import FakeSpeech, speech
from test_whisper_cpp import whisper

RATE = 16_000
ME, THEM = Channel.ME, Channel.THEM
# A meeting of three files a side, cut at different moments as pauses fall differently, in
# seconds from its start. The last of each is the one still open.
FILES = {ME: [(0, 30), (30, 28), (58, 6)], THEM: [(0, 33), (33, 30), (63, 5)]}


def speech_wav(path: Path, seconds: float, seed: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        frames = int(seconds * RATE)
        # Loud and quiet by turns, so a delay can be measured.
        samples = (
            (i * (seed + 3)) % 9_000 if (i // 7_000 + seed) % 3 else 5 for i in range(frames)
        )
        w.writeframes(array("h", samples).tobytes())


def leave_open(path: Path) -> None:
    """As AVAudioFile leaves a file it is still writing: a header that says it is empty."""
    data = bytearray(path.read_bytes())
    data[40:44] = struct.pack("<I", 0)
    path.write_bytes(data)


def record(root: Path, files: dict[Channel, int], *, stopped: bool = False) -> Path:
    """The folder once each channel has that many files, the newest one still open."""
    audio = root / "m" / "audio"
    for channel, count in files.items():
        for i, (start, seconds) in enumerate(FILES[channel][:count]):
            path = audio / f"{channel}.{start * 1000}.wav"
            open_now = i == count - 1 and not stopped
            if not path.exists() or i == count - 1 or i == count - 2:
                # The recorder replaces nothing it has closed: only write what is new.
                if (root / "closed" / path.name).exists():
                    continue
                speech_wav(path, seconds, i + (channel is THEM))
                if open_now:
                    leave_open(path)
                else:
                    (root / "closed").mkdir(exist_ok=True)
                    (root / "closed" / path.name).touch()
    meta = {"title": "m", "startedAt": "2026-12-01T10:00:00Z", "language": "auto"}
    (root / "m" / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return root / "m"


class Tools:
    """Fakes of whisper.cpp whose answers depend on what they hear, and count their calls."""

    def __init__(self, languages: dict[str, str] | None = None) -> None:
        self.languages = languages or {}
        self.heard: list[int] = []  # clips per transcription
        self.vads: list[str] = []
        self.detections = 0

    def __call__(self, cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        files = [Path(cmd[i + 1]) for i, a in enumerate(cmd) if a == "-f"]
        if Path(cmd[3]).name == "whisper-vad-speech-segments":
            self.vads.append(files[0].stem)
            with wave.open(str(files[0])) as w:
                end = w.getnframes() * 100 // RATE
            spans = [(20, min(end, 1200)), (1900, end)] if end > 1900 else [(20, end)]
            out = "".join(f"Speech segment 0: start = {a}.0, end = {b}.0\n" for a, b in spans)
            return subprocess.CompletedProcess(cmd, 0, out, "")
        if "-dl" in cmd:
            self.detections += 1
            with wave.open(str(files[0])) as w:
                seconds = w.getnframes() // RATE
            language = "pt" if seconds >= self.languages.get("pt from", 0) else "en"
            return subprocess.CompletedProcess(cmd, 0, "", f"auto-detected language: {language}\n")
        self.heard.append(len(files))
        for f in files:
            with wave.open(str(f)) as w:
                frames = w.readframes(w.getnframes())
            words = f" {cmd[cmd.index('-l') + 1]} {sum(frames[::50])}"
            items = [{"offsets": {"from": 0, "to": len(frames) // 32}, "text": words}]
            Path(f"{f}.json").write_text(json.dumps({"transcription": items}), "utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")


class TwoVoices(FakeSpeech):
    """Two people in every file, whoever the sample says."""

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        if cmd[4] == "diarize":
            turns = [{"start": 0.0, "end": 12.0, "speaker": 0}]
            with wave.open(cmd[-1]) as w:
                if w.getnframes() > 20 * RATE:
                    turns.append({"start": 18.0, "end": 26.0, "speaker": 1})
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"segments": turns}), "")
        with wave.open(cmd[-1]) as w:
            n = w.getnframes()
        vector = [3.0, 0.1] if n > 9 * RATE else [0.1, 3.0]
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"embedding": vector}), "")


def engines(root: Path, tools: Tools, voices: FakeSpeech, *, echo: bool = False) -> Engines:
    return Engines(Converter(), Canceller(removes=echo), whisper(root, tools), speech(voices))


def job(root: Path, tools: Tools, voices: FakeSpeech, *, echo: bool = False) -> list[str]:
    lines: list[str] = []
    transcribe_meeting(
        LocalFolderRepository(root),
        "m",
        "auto",
        engines(root, tools, voices, echo=echo),
        keep_audio=True,
        log=lines.append,
    )
    return lines


def ahead(root: Path, tools: Tools, voices: FakeSpeech, *, echo: bool = False) -> list[str]:
    """Runs until nothing is ready, and returns what was done."""
    done = []
    while chunk := transcribe_next(
        LocalFolderRepository(root),
        "m",
        "auto",
        engines(root, tools, voices, echo=echo),
        lambda _: None,
    ):
        done.append(f"{chunk.channel}.{chunk.offset_ms}")
    return done


def results(folder: Path) -> dict[str, bytes]:
    """Everything the job writes, by path."""
    return {
        str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()
    }


STAGES = ({ME: 1, THEM: 1}, {ME: 2, THEM: 1}, {ME: 2, THEM: 2}, {ME: 3, THEM: 3})


@pytest.mark.parametrize("echo", [False, True])
def test_the_result_is_the_same_byte_for_byte(tmp_path: Path, echo: bool) -> None:
    plain = record(tmp_path / "plain", STAGES[-1], stopped=True)
    job(tmp_path / "plain", Tools(), TwoVoices(), echo=echo)

    root = tmp_path / "ahead"
    done = []
    for stage in STAGES:
        record(root, stage)
        done.append(ahead(root, Tools(), TwoVoices(), echo=echo))
    # The first mic file ends at 30 s, while the system audio's first is still open, so it
    # waits for that one; the second (to 58 s) waits for the system audio's second. Of two
    # that start together, the system audio goes first: most of the speech is there.
    assert done == [[], [], ["them.0", "me.0"], ["me.30000", "them.33000"]]

    folder = record(root, STAGES[-1], stopped=True)
    for channel in Channel:  # Stop closes the last ones
        speech_wav(
            folder / "audio" / f"{channel}.{FILES[channel][2][0] * 1000}.wav",
            FILES[channel][2][1],
            2 + (channel is THEM),
        )
    tools, voices = Tools(), TwoVoices()
    lines = job(root, tools, voices, echo=echo)
    assert "4 files were transcribed during the recording" in lines
    assert results(folder) == results(plain)
    # Only the last file of each channel was left.
    assert sorted(tools.vads) == ["me.58000", "them.63000"]
    assert sum(c[4] == "diarize" for c in voices.calls) == 1
    assert {Path(c[-1]).name.split(".")[1] for c in voices.calls} == {"63000"}


def test_an_open_file_is_never_touched(tmp_path: Path) -> None:
    folder = record(tmp_path, {ME: 2, THEM: 2})
    # The next file is created just before the last one is closed.
    leave_open(folder / "audio" / "them.0.wav")
    before = {p: p.read_bytes() for p in folder.glob("audio/*.wav")}
    repo = LocalFolderRepository(tmp_path)
    assert closed_chunks(repo, "m") == [AudioChunk(ME, 0)]
    # The mic file is closed, but the system audio of that moment is not.
    assert ahead(tmp_path, Tools(), TwoVoices()) == []
    assert {p: p.read_bytes() for p in folder.glob("audio/*.wav")} == before


def test_the_newest_file_is_left_alone_even_if_it_looks_closed(tmp_path: Path) -> None:
    record(tmp_path, {ME: 1, THEM: 2}, stopped=True)
    repo = LocalFolderRepository(tmp_path)
    assert closed_chunks(repo, "m") == [AudioChunk(THEM, 0)]


def test_a_wrong_guess_of_the_language_is_done_again(tmp_path: Path) -> None:
    # Told by a longer sample: the first file of each channel is taken for English.
    languages = {"pt from": 28}
    record(tmp_path, {ME: 2, THEM: 2})
    assert ahead(tmp_path, Tools(languages), TwoVoices()) == ["them.0", "me.0"]
    folder = record(tmp_path, {ME: 2, THEM: 2}, stopped=True)
    for channel in Channel:
        start, seconds = FILES[channel][1]
        speech_wav(
            folder / "audio" / f"{channel}.{start * 1000}.wav", seconds, 1 + (channel is THEM)
        )

    def languages_now() -> dict[str, str]:
        files = folder.glob("audio/*.0.json")
        return {p.stem: json.loads(p.read_text("utf-8"))["language"] for p in files}

    assert languages_now() == {"me.0": "en", "them.0": "en"}
    job(tmp_path, Tools(languages), TwoVoices())
    assert languages_now() == {"me.0": "pt", "them.0": "pt"}


def test_transcribing_again_starts_from_the_audio(tmp_path: Path) -> None:
    record(tmp_path, STAGES[-1])
    ahead(tmp_path, Tools(), TwoVoices())
    folder = record(tmp_path, STAGES[-1], stopped=True)
    job(tmp_path, Tools(), TwoVoices())
    assert not (folder / "audio" / "ahead.json").exists()
    tools = Tools()
    job(tmp_path, tools, TwoVoices())
    assert len(tools.vads) == 6


def test_another_model_or_an_unreadable_record_starts_from_the_audio(tmp_path: Path) -> None:
    folder = record(tmp_path, {ME: 2, THEM: 2})
    ahead(tmp_path, Tools(), TwoVoices())
    record_file = folder / "audio" / "ahead.json"
    data = json.loads(record_file.read_text("utf-8"))
    repo = LocalFolderRepository(tmp_path)
    for text in (json.dumps({**data, "model": "ggml-tiny.bin"}), "{"):
        record_file.write_text(text, "utf-8")
        tools = Tools()
        chunk = transcribe_next(repo, "m", "auto", engines(tmp_path, tools, TwoVoices()), print)
        assert chunk == AudioChunk(THEM, 0)


def test_a_killed_speech_saves_no_voices(tmp_path: Path) -> None:
    folder = record(tmp_path, {ME: 1, THEM: 2})
    assert ahead(tmp_path, Tools(), FakeSpeech({"them.0": "error"})) == ["them.0"]
    assert (folder / "audio" / "them.0.json").exists()
    assert not list(folder.glob("audio/speakers/*"))


def test_a_mic_file_waits_for_the_first_system_audio(tmp_path: Path) -> None:
    # Both devices restarted in the first seconds, and only the mic's first file was kept.
    audio = tmp_path / "m" / "audio"
    speech_wav(audio / "me.0.wav", 1.5, 1)
    for name in ("me.1600.wav", "them.4100.wav"):
        speech_wav(audio / name, 5, 2)
        leave_open(audio / name)
    record(tmp_path, {})
    assert ahead(tmp_path, Tools(), TwoVoices()) == []


def test_a_mic_file_waits_for_the_ones_before_it(tmp_path: Path) -> None:
    # me.0 was never closed right. The job repairs it, and cleans me.30000 with its delay.
    folder = record(tmp_path, {ME: 3, THEM: 3})
    leave_open(folder / "audio/me.0.wav")
    assert ahead(tmp_path, Tools(), TwoVoices()) == ["them.0", "them.33000"]


def test_without_speexdsp_the_mic_is_left_to_the_job(tmp_path: Path) -> None:
    record(tmp_path, {ME: 2, THEM: 2})
    tools = engines(tmp_path, Tools(), TwoVoices())
    without = Engines(tools.converter, None, tools.recognizer, tools.voices)
    repo = LocalFolderRepository(tmp_path)
    assert transcribe_next(repo, "m", "auto", without, print) == AudioChunk(THEM, 0)
    assert transcribe_next(repo, "m", "auto", without, print) is None
