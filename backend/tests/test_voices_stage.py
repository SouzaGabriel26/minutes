"""Voice separation against a fake `speech` tool, and against `scripts/diarize.py`
run on the same fake: both must write the same files and print the same lines."""

import importlib.util
import json
import shutil
import subprocess
import types
import wave
from array import array
from pathlib import Path
from typing import Any

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.speech_cli import SpeechCLI
from minutes.domain.transcript import VoiceTurn
from minutes.ports.voice_engine import VoiceEngine
from minutes.voices.stage import separate_voices

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "diarize.py"
RATE = 16_000

# The diarizer's answer per chunk stem: (start s, end s, local speaker).
DIARIZATION: dict[str, list[tuple[float, float, Any]]] = {
    "them.0": [(0.5, 12.25, 0), (12.5, 20.0, 1), (21.0, 50.0, 0), (50.5, 59.9, 1)],
    # Speaker 2 says too little for an embedding; the last turn runs past the file.
    "them.300000": [(0.0, 9.0, 1), (9.5, 10.5, 2), (11.0, 30.0, 0), (30.0, 61.0, 1)],
    "them.900000": [(1.0, 20.0, "SPEAKER_1"), (20.0, 40.0, "SPEAKER_0")],
}
# Who each local speaker really is: the same person gets close embeddings in every file.
PERSON = {
    ("them.0", "0"): 0,
    ("them.0", "1"): 1,
    ("them.300000", "0"): 1,
    ("them.300000", "1"): 2,
    ("them.900000", "SPEAKER_1"): 0,
    ("them.900000", "SPEAKER_0"): 2,
}


def write_wav(path: Path, seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        frames = int(seconds * RATE)
        w.writeframes(array("h", (i % 30_000 for i in range(frames))).tobytes())


def write_whisper(path: Path, items: int) -> None:
    transcription = [{"offsets": {"from": 0, "to": 1000}, "text": " hi"}] * items
    path.write_text(json.dumps({"language": "en", "transcription": transcription}), "utf-8")


def make_meeting(root: Path) -> Path:
    folder = root / "m"
    audio = folder / "audio"
    write_wav(audio / "me.0.wav", 3)
    write_wav(audio / "them.0.wav", 60)
    write_wav(audio / "them.300000.wav", 60)
    write_wav(audio / "them.600000.wav", 0.5)  # shorter than a second: skipped
    write_wav(audio / "them.750000.wav", 30)
    write_whisper(audio / "them.750000.json", 0)  # Whisper heard nothing: skipped
    write_wav(audio / "them.900000.wav", 45)
    write_whisper(audio / "them.900000.json", 3)
    meta = {"title": "m", "startedAt": "2026-12-01T10:00:00Z", "language": "auto"}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


class FakeSpeech:
    """Answers like `speech diarize` and `speech embed-speaker`, with progress lines first."""

    def __init__(self, fail: dict[str, str] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail or {}  # file stem -> "download" (no network) or "error"

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[:3] == ["nice", "-n", "10"] and Path(cmd[3]).name == "speech"
        assert kwargs["timeout"] == 300
        self.calls.append(cmd)
        wav = Path(cmd[-1])
        stem = wav.stem if cmd[4] == "diarize" else wav.stem.rsplit(".", 1)[0]
        failure = self.fail.get(stem)
        if failure == "download":
            return subprocess.CompletedProcess(cmd, 1, "", "Error: failedToDownload(model)")
        if failure == "error":
            return subprocess.CompletedProcess(cmd, 1, "", "Error: bad audio")
        if cmd[4] == "diarize":
            segments = [{"start": a, "end": b, "speaker": s} for a, b, s in DIARIZATION[stem]]
            data: dict[str, Any] = {"segments": segments, "numSpeakers": 2}
        else:
            speaker = wav.stem.rsplit(".", 1)[1]
            with wave.open(str(wav)) as w:
                frames = w.getnframes()
            # Close to the person's axis, nudged by the sample length, so a wrongly
            # cut sample changes the embedding.
            vector = [0.05 + (frames % 97) / 1000] * 4
            vector[PERSON[(stem, speaker)]] = 3.0
            data = {"embedding": vector}
        return subprocess.CompletedProcess(cmd, 0, "Loading model...\n" + json.dumps(data), "")


def speech(run: FakeSpeech) -> SpeechCLI:
    return SpeechCLI("/bin/speech", run)


def test_satisfies_the_protocol() -> None:
    _: VoiceEngine = speech(FakeSpeech())


def test_the_same_person_gets_the_same_voice_in_every_file(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    repo = LocalFolderRepository(tmp_path)
    turns = separate_voices(repo, "m", speech(FakeSpeech()), lambda _: None)
    assert turns is not None
    assert repo.load_voice_turns("m") == turns

    def voice_at(ms: int) -> int | None:
        return next(t.voice for t in turns if t.start_ms <= ms < t.end_ms)

    assert voice_at(1_000) == voice_at(905_000)  # person 0
    assert voice_at(13_000) == voice_at(311_000)  # person 1
    assert voice_at(301_000) == voice_at(930_000)  # person 2
    assert len({voice_at(1_000), voice_at(13_000), voice_at(301_000)}) == 3
    # Too short for an embedding: it takes the one voice not already in its file.
    assert VoiceTurn(309_500, 310_500, voice_at(1_000)) in turns


def test_a_second_run_reads_the_cache(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    repo = LocalFolderRepository(tmp_path)
    first = separate_voices(repo, "m", speech(FakeSpeech()), lambda _: None)
    again = FakeSpeech()
    assert separate_voices(repo, "m", speech(again), lambda _: None) == first
    assert again.calls == []
    cached = sorted(p.name for p in (tmp_path / "m" / "audio" / "speakers").iterdir())
    assert cached == ["them.0.json", "them.300000.json", "them.900000.json", "turns.json"]


def test_without_speech_nothing_is_written(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    lines: list[str] = []
    engine = SpeechCLI("speech", FakeSpeech())  # not found on PATH
    assert separate_voices(LocalFolderRepository(tmp_path), "m", engine, lines.append) is None
    assert lines == ['speech is not installed (run setup.sh): the other side stays a single "Them"']
    assert not (tmp_path / "m" / "audio" / "speakers").exists()


def test_a_hung_speech_stops_the_stage(tmp_path: Path) -> None:
    make_meeting(tmp_path)

    def hang(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

    lines: list[str] = []
    turns = separate_voices(
        LocalFolderRepository(tmp_path), "m", SpeechCLI("/s", hang), lines.append
    )
    assert turns == []
    assert "Voice separation stopped: speech can't run (no answer after 300 s)" in lines


def load_script(run: FakeSpeech) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("diarize_script_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.subprocess = types.SimpleNamespace(  # type: ignore[attr-defined]
        run=run, TimeoutExpired=subprocess.TimeoutExpired
    )
    module.shutil = types.SimpleNamespace(  # type: ignore[attr-defined]
        which=lambda name: f"/bin/{name}", rmtree=shutil.rmtree
    )
    return module


@pytest.mark.parametrize(
    "fail",
    [
        {},
        {"them.300000": "download"},  # offline: the rest of the meeting stays "Them"
        {"them.0": "error"},  # one bad file loses its labels
        {"them.0.0": "error"},  # one speaker loses its embedding
    ],
)
@pytest.mark.parametrize("cached", [False, True])
def test_writes_what_diarize_py_writes(
    tmp_path: Path, fail: dict[str, str], cached: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    script_folder = make_meeting(tmp_path / "script")
    port_folder = make_meeting(tmp_path / "port")
    if cached:
        # A run cancelled after the first file: both start from the script's cache.
        load_script(FakeSpeech()).main(str(script_folder))
        for folder in (script_folder, port_folder):
            speakers = folder / "audio" / "speakers"
            speakers.mkdir(exist_ok=True)
            source = script_folder / "audio" / "speakers" / "them.0.json"
            (speakers / "them.0.json").write_bytes(source.read_bytes())
            for other in speakers.iterdir():
                if other.name != "them.0.json":
                    other.unlink()
        capsys.readouterr()

    script_run = FakeSpeech(fail)
    load_script(script_run).main(str(script_folder))
    script_lines = capsys.readouterr().out.splitlines()

    port_run = FakeSpeech(fail)
    port_lines: list[str] = []
    repo = LocalFolderRepository(port_folder.parent)
    separate_voices(repo, port_folder.name, speech(port_run), port_lines.append)

    assert port_lines == script_lines
    script_files = sorted(p.name for p in (script_folder / "audio" / "speakers").iterdir())
    assert script_files == sorted(p.name for p in (port_folder / "audio" / "speakers").iterdir())
    for name in script_files:
        expected = (script_folder / "audio" / "speakers" / name).read_text(encoding="utf-8")
        assert (port_folder / "audio" / "speakers" / name).read_text(encoding="utf-8") == expected

    def shape(calls: list[list[str]]) -> list[list[str]]:
        return [[Path(a).name for a in c] for c in calls]

    assert shape(port_run.calls) == shape(script_run.calls)
