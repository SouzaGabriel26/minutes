"""The whisper.cpp adapter against a fake whisper.cpp."""

import json
import subprocess
import wave
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.whisper_cpp import WhisperCpp
from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.transcript import ChunkTranscript
from minutes.ports.chunk_transcriber import ChunkAudio, ChunkTranscriber
from minutes.ports.transcriber import TranscriptionError
from minutes.transcription.stage import transcribe_audio

RATE = 16_000
THEM = [AudioChunk(Channel.THEM, 0), AudioChunk(Channel.THEM, 300_000)]

# Speech per chunk stem, as whisper-vad-speech-segments prints it (centiseconds).
VAD = {
    "me.0": [(50, 300), (500, 800)],
    "them.0": [(10, 2900), (3000, 3500), (5000, 5600)],
    "them.300000": [(100, 400)],
}


def write_wav(path: Path, seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        # A ramp, so a clip cut at the wrong place has other frames.
        frames = int(seconds * RATE)
        w.writeframes(b"".join((i % 30_000).to_bytes(2, "little") for i in range(frames)))


def frames_of(path: Path) -> int:
    with wave.open(str(path)) as w:
        return w.getnframes()


class FakeWhisper:
    """Answers like whisper.cpp's tools, from the files it is given."""

    def __init__(self, fail: str | None = None) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[:3] == ["nice", "-n", "10"]
        self.calls.append(cmd)
        tool = Path(cmd[3]).name
        files = [Path(cmd[i + 1]) for i, a in enumerate(cmd) if a == "-f"]
        if tool == self.fail:
            return subprocess.CompletedProcess(cmd, 1, "", "error: boom")
        if tool == "whisper-vad-speech-segments":
            regions = VAD[files[0].stem]
            out = "".join(
                f"Speech segment {i}: start = {a:.2f}, end = {b:.2f}\n"
                for i, (a, b) in enumerate(regions)
            )
            return subprocess.CompletedProcess(cmd, 0, out, "")
        if "-dl" in cmd:
            # The language depends on the sample, so a wrong sample shows.
            lang = "pt" if frames_of(files[0]) > 200_000 else "en"
            return subprocess.CompletedProcess(cmd, 0, "", f"auto-detected language: {lang}\n")
        lang = cmd[cmd.index("-l") + 1]
        for f in files:
            n = frames_of(f)
            items = [
                {"offsets": {"from": 0, "to": n * 1000 // RATE // 2}, "text": f" {lang} {n}"},
                {"offsets": {"from": 100, "to": n * 1000 // RATE}, "text": " ç�"},
            ]
            Path(f"{f}.json").write_text(json.dumps({"transcription": items}), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, "", "")


def make_meeting(root: Path) -> Path:
    folder = root / "m"
    write_wav(folder / "audio" / "me.0.wav", 10)
    write_wav(folder / "audio" / "me.300000.wav", 0)  # Stop right after a cut
    write_wav(folder / "audio" / "them.0.wav", 60)
    write_wav(folder / "audio" / "them.300000.wav", 5)
    meta = {"title": "m", "startedAt": "2026-12-01T10:00:00Z", "language": "auto"}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def whisper_paths(tmp_path: Path) -> tuple[Path, Path]:
    # The real file names, as setup.sh downloads them.
    models = tmp_path / "models"
    model, vad = models / "ggml-large-v3-turbo-q5_0.bin", models / "ggml-silero-v5.1.2.bin"
    model.parent.mkdir(exist_ok=True)
    model.touch()
    vad.touch()
    return model, vad


def whisper(tmp_path: Path, run: FakeWhisper) -> WhisperCpp:
    model, vad = whisper_paths(tmp_path)
    return WhisperCpp(model, vad, "/bin/whisper-cli", "/bin/whisper-vad-speech-segments", run)


def test_satisfies_the_protocol(tmp_path: Path) -> None:
    _: ChunkTranscriber = whisper(tmp_path, FakeWhisper())


def test_segments_land_on_the_meeting_timeline(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path)
    chunk = AudioChunk(Channel.THEM, 300_000)
    [result] = whisper(tmp_path, FakeWhisper()).transcribe(
        [ChunkAudio(chunk, folder / "audio" / "them.300000.wav")], "en", lambda _: None
    )
    # One clip: 1000..4000 ms padded by 200 ms (3.4 s), at 300 s into the meeting.
    assert result.speech_clips == 1
    assert result.transcript.language == "en"
    first = result.transcript.segments[0]
    assert (first.channel, first.start_ms, first.end_ms) == (Channel.THEM, 300_800, 302_500)
    assert first.text == " en 54400"


def test_language_is_detected_once_per_channel_and_one_run_per_language(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path)
    run = FakeWhisper()
    repo = LocalFolderRepository(tmp_path)
    lines: list[str] = []
    results = transcribe_audio(repo, folder.name, whisper(tmp_path, run), "auto", lines.append)
    assert {r.chunk: r.transcript.language for r in results} == {
        AudioChunk(Channel.ME, 0): "en",
        AudioChunk(Channel.ME, 300_000): "en",
        AudioChunk(Channel.THEM, 0): "pt",
        AudioChunk(Channel.THEM, 300_000): "pt",
    }
    assert sum("-dl" in c for c in run.calls) == 2
    oj = [c for c in run.calls if "-oj" in c]
    assert [(c[c.index("-l") + 1], c.count("-f")) for c in oj] == [("en", 1), ("pt", 4)]
    # The empty file has no clips and never reaches the VAD.
    assert sum(Path(c[3]).name == "whisper-vad-speech-segments" for c in run.calls) == 3
    assert lines[:4] == [f"STATUS Finding speech ({i}/4)" for i in range(1, 5)]
    assert (folder / "audio" / "me.300000.json").exists()


def test_a_fixed_language_skips_detection(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    run = FakeWhisper()
    transcribe_audio(LocalFolderRepository(tmp_path), "m", whisper(tmp_path, run), "pt", print)
    assert not any("-dl" in c for c in run.calls)
    assert [c.count("-f") for c in run.calls if "-oj" in c] == [5]  # me 1 clip, them 4


def test_many_clips_are_split_into_batches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("minutes.adapters.whisper_cpp.WHISPER_BATCH", 2)
    make_meeting(tmp_path)
    run = FakeWhisper()
    transcribe_audio(LocalFolderRepository(tmp_path), "m", whisper(tmp_path, run), "pt", print)
    assert [c.count("-f") for c in run.calls if "-oj" in c] == [2, 2, 1]


@pytest.mark.parametrize("tool", ["whisper-vad-speech-segments", "whisper-cli"])
def test_a_failing_tool_raises(tmp_path: Path, tool: str) -> None:
    make_meeting(tmp_path)
    with pytest.raises(TranscriptionError, match=f"{tool} exited 1.*boom"):
        transcribe_audio(
            LocalFolderRepository(tmp_path), "m", whisper(tmp_path, FakeWhisper(tool)), "pt", print
        )
    assert not (tmp_path / "m" / "audio" / "me.0.json").exists()  # nothing half-saved


def test_missing_tools_or_models_say_run_setup(tmp_path: Path) -> None:
    audio = [ChunkAudio(AudioChunk(Channel.ME, 0), tmp_path / "me.0.wav")]
    no_tool = WhisperCpp(tmp_path, tmp_path, "whisper-cli", "/bin/vad", FakeWhisper())
    with pytest.raises(TranscriptionError, match="Missing whisper-cli — run setup.sh"):
        no_tool.transcribe(audio, "pt", print)
    no_model = WhisperCpp(tmp_path / "x.bin", tmp_path, "/bin/w", "/bin/vad", FakeWhisper())
    with pytest.raises(TranscriptionError, match="Missing Whisper model .*x.bin — run setup.sh"):
        no_model.transcribe(audio, "pt", print)


def test_a_hung_tool_raises(tmp_path: Path) -> None:
    make_meeting(tmp_path)

    def hang(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert kwargs["timeout"] == 5
        raise subprocess.TimeoutExpired(cmd, 5)

    w = WhisperCpp(*whisper_paths(tmp_path), "/bin/whisper-cli", "/bin/vad", hang, timeout_s=5)
    with pytest.raises(TranscriptionError, match="vad: no answer after 5 s"):
        transcribe_audio(LocalFolderRepository(tmp_path), "m", w, "pt", print)


def test_without_vad_whisper_hears_fixed_windows(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path)
    run = FakeWhisper()
    model, vad = whisper_paths(tmp_path)
    engine = WhisperCpp(
        model, vad, "/bin/whisper-cli", "/bin/whisper-vad-speech-segments", run, vad=False
    )
    [result] = engine.transcribe(
        [ChunkAudio(AudioChunk(Channel.THEM, 0), folder / "audio" / "them.0.wav")],
        "en",
        lambda _: None,
    )
    # 60 s in 28 s windows: 28 + 28 + 4, and the VAD tool never runs.
    assert result.speech_clips == 3
    assert not [c for c in run.calls if Path(c[3]).name == "whisper-vad-speech-segments"]


def test_a_file_heard_before_is_kept_unless_the_language_changed(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path)
    paths = {c: folder / "audio" / f"them.{c.offset_ms}.wav" for c in THEM}
    first, second = THEM
    engine = whisper(tmp_path, FakeWhisper())
    whole = engine.transcribe([ChunkAudio(c, paths[c]) for c in THEM], "auto", lambda _: None)
    heard = {r.chunk: r for r in whole}
    assert heard[first].speech_clips == 3

    # Its clips still count for the language, and only the other file is worked on.
    run = FakeWhisper()
    audio = [ChunkAudio(first, paths[first], heard[first]), ChunkAudio(second, paths[second])]
    assert whisper(tmp_path, run).transcribe(audio, "auto", lambda _: None) == whole
    assert [c.count("-f") for c in run.calls] == [1, 1, 1]  # VAD, language, one clip

    english = replace(heard[first], transcript=ChunkTranscript("en", ()))
    audio[0] = ChunkAudio(first, paths[first], english)
    assert whisper(tmp_path, FakeWhisper()).transcribe(audio, "auto", lambda _: None) == whole
    audio[0] = ChunkAudio(first, paths[first], english, settled=True)
    settled = whisper(tmp_path, FakeWhisper()).transcribe(audio, "auto", lambda _: None)
    assert settled == [english, whole[1]]
