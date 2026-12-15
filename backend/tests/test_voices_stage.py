"""Voice separation against a fake `speech` tool."""

import json
import subprocess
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
    return SpeechCLI("/bin/speech", run, reachable=lambda: True)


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
        LocalFolderRepository(tmp_path),
        "m",
        SpeechCLI("/s", hang, reachable=lambda: True),
        lines.append,
    )
    assert turns == []
    assert "Voice separation stopped: speech can't run (no answer after 300 s)" in lines


def test_offline_stops_the_stage_and_keeps_what_was_found(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    lines: list[str] = []
    turns = separate_voices(
        LocalFolderRepository(tmp_path),
        "m",
        speech(FakeSpeech({"them.300000": "download"})),
        lines.append,
    )
    assert "Voice separation stopped: speech can't run (it needs the network to start)" in lines
    # Only the first file has voices; the rest of the meeting stays plain "Them".
    assert turns and all(t.start_ms < 300_000 for t in turns)


def test_a_file_that_fails_loses_only_its_own_labels(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    lines: list[str] = []
    turns = separate_voices(
        LocalFolderRepository(tmp_path), "m", speech(FakeSpeech({"them.0": "error"})), lines.append
    )
    assert "them.0.wav: diarization failed (Error: bad audio)" in lines
    assert turns and all(t.start_ms >= 300_000 for t in turns)
    assert len({t.voice for t in turns}) == 3


def test_a_failed_embedding_keeps_the_file_s_turns(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    turns = separate_voices(
        LocalFolderRepository(tmp_path),
        "m",
        speech(FakeSpeech({"them.0.0": "error"})),
        lambda _: None,
    )
    assert turns and any(t.start_ms < 300_000 for t in turns)


def test_without_the_network_the_stage_stops_before_running_speech(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    fake = FakeSpeech()
    checks: list[bool] = []

    def offline() -> bool:
        checks.append(False)
        return False

    lines: list[str] = []
    engine = SpeechCLI("/bin/speech", fake, reachable=offline)
    turns = separate_voices(LocalFolderRepository(tmp_path), "m", engine, lines.append)
    assert turns == [] and fake.calls == [] and checks == [False]
    assert "Voice separation stopped: speech can't run (no network: speech needs it to start)" in (
        lines
    )


def test_cached_files_keep_their_voices_offline(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    repo = LocalFolderRepository(tmp_path)
    first = separate_voices(repo, "m", speech(FakeSpeech()), lambda _: None)
    offline = SpeechCLI("/bin/speech", FakeSpeech(), reachable=lambda: False)
    assert separate_voices(repo, "m", offline, lambda _: None) == first


def test_the_attendee_cap_reaches_speech_and_older_builds_run_without_it(
    tmp_path: Path,
) -> None:
    make_meeting(tmp_path)
    fake = FakeSpeech()
    separate_voices(LocalFolderRepository(tmp_path), "m", speech(fake), lambda _: None, 2)
    diarized = [c for c in fake.calls if c[4] == "diarize"]
    assert all(c[-3:-1] == ["--max-speakers", "2"] for c in diarized)

    class Older(FakeSpeech):
        def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if "--max-speakers" in cmd:
                self.calls.append(cmd)
                usage = "Error: Unknown option '--max-speakers'\\nUsage: speech diarize <audio>"
                return subprocess.CompletedProcess(cmd, 64, "", usage)
            return super().__call__(cmd, **kwargs)

    folder = tmp_path / "older"
    make_meeting(folder)
    older = Older()
    turns = separate_voices(LocalFolderRepository(folder), "m", speech(older), lambda _: None, 2)
    assert turns
    flagged = [c for c in older.calls if "--max-speakers" in c]
    assert len(flagged) == 1  # tried once, then never again


def test_the_network_check_goes_to_the_proxy_when_there_is_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket as socket_module

    from minutes.adapters import speech_cli

    tried: list[tuple[str, int]] = []

    class Conn:
        def __enter__(self) -> "Conn":
            return self

        def __exit__(self, *args: object) -> None:
            pass

    def connect(address: tuple[str, int], timeout: float) -> Conn:
        tried.append(address)
        return Conn()

    monkeypatch.setattr(socket_module, "create_connection", connect)
    monkeypatch.delenv("HF_ENDPOINT", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    assert speech_cli.hub_reachable()
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.local:3128")
    assert speech_cli.hub_reachable()
    assert tried == [("huggingface.co", 443), ("proxy.local", 3128)]


def test_a_failing_file_does_not_cost_the_flag_for_the_next_ones(tmp_path: Path) -> None:
    class Flaky(FakeSpeech):
        failed = False

        def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            if "diarize" in cmd and not self.failed:
                self.failed = True
                self.calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 1, "", "Error: model crashed")
            return super().__call__(cmd, **kwargs)

    make_meeting(tmp_path)
    flaky = Flaky()
    separate_voices(LocalFolderRepository(tmp_path), "m", speech(flaky), lambda _: None, 2)
    diarized = [c for c in flaky.calls if c[4] == "diarize"]
    assert len(diarized) > 1
    assert all("--max-speakers" in c for c in diarized)


@pytest.mark.parametrize(
    ("hints", "flagged"), [("all", True), ("diarize", True), ("link", False), ("none", False)]
)
def test_voice_hints_pick_who_gets_the_attendee_count(
    tmp_path: Path, hints: str, flagged: bool
) -> None:
    make_meeting(tmp_path)
    fake = FakeSpeech()
    separate_voices(
        LocalFolderRepository(tmp_path), "m", speech(fake), lambda _: None, 2, hints=hints
    )
    diarized = [c for c in fake.calls if c[4] == "diarize"]
    assert diarized
    assert all(("--max-speakers" in c) == flagged for c in diarized)


def test_unknown_voice_hints_are_refused(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    with pytest.raises(ValueError, match="voice hints"):
        separate_voices(
            LocalFolderRepository(tmp_path), "m", speech(FakeSpeech()), lambda _: None, 2, hints="x"
        )
