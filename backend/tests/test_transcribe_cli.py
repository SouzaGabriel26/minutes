"""`minutes transcribe` as the app runs it: a separate process, with fake
whisper.cpp, ffmpeg and speech tools on PATH, cancelled with SIGTERM to its
process group at every step and then run again."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
import wave
from collections.abc import Iterator
from pathlib import Path

import pytest

from minutes.formats.transcript_md import decode_transcript

RATE = 16_000

# One Python file answers for every tool, by the name it was started as. A tool
# named in $FAKE_HANG writes $FAKE_HANG_MARK and sleeps, so a test can cancel it
# mid-run (whisper-cli only when transcribing, not when detecting the language).
FAKE_TOOL = f"""#!{sys.executable}
import json, os, sys, time, wave
tool = os.path.basename(sys.argv[0])
args = sys.argv[1:]
if os.environ.get("FAKE_HANG") in (tool, f"{{tool}} {{args[0]}}") and "-dl" not in args:
    open(os.environ["FAKE_HANG_MARK"], "w").close()
    time.sleep(60)
files = [args[i + 1] for i, a in enumerate(args) if a == "-f"]
if tool == "whisper-vad-speech-segments":
    print("Speech segment 0: start = 0.20, end = 1.80")
elif tool == "whisper-cli" and "-dl" in args:
    print("auto-detected language: en", file=sys.stderr)
elif tool == "whisper-cli":
    for n, f in enumerate(files):
        text = " good morning" if "/me." in f else " hi there " + str(n)
        items = [{{"offsets": {{"from": 0, "to": 900}}, "text": text}}]
        with open(f + ".json", "w") as out:
            json.dump({{"transcription": items}}, out)
elif tool == "speech" and args[0] == "diarize":
    print("Loading...")
    print(json.dumps({{"segments": [{{"start": 0.0, "end": 2.5, "speaker": 0}}]}}))
elif tool == "speech":
    print(json.dumps({{"embedding": [1.0, 0.0, 0.0]}}))
"""


def write_wav(path: Path, seconds: float, sample: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(sample.to_bytes(2, "little") * int(seconds * RATE))


@pytest.fixture
def hub() -> Iterator[str]:
    """A local listener standing in for the Hugging Face Hub, so speech's network
    check passes without the network."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        yield f"http://127.0.0.1:{server.getsockname()[1]}"


@pytest.fixture
def env(tmp_path: Path, hub: str) -> dict[str, str]:
    """A HOME with the Whisper models and a PATH whose tools are all fakes."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("whisper-cli", "whisper-vad-speech-segments", "ffmpeg", "speech"):
        (bin_dir / tool).write_text(FAKE_TOOL, encoding="utf-8")
        (bin_dir / tool).chmod(0o755)
    models = tmp_path / "home" / "Library" / "Application Support" / "Minutes" / "models"
    models.mkdir(parents=True)
    for model in ("ggml-large-v3-turbo-q5_0.bin", "ggml-silero-v5.1.2.bin"):
        (models / model).touch()
    # nice comes from the system; Homebrew's folders are searched after PATH, so
    # the fakes win over any real tool there.
    path = os.pathsep.join([str(bin_dir), "/usr/bin", "/bin"])
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("MINUTES_", "FAKE_"))}
    return {**clean, "HOME": str(tmp_path / "home"), "PATH": path, "HF_ENDPOINT": hub}


def meeting(root: Path, sample: int = 0) -> Path:
    folder = root / "meetings" / "Weekly sync"
    for name in ("me.0", "me.300000", "them.0", "them.300000"):
        write_wav(folder / "audio" / f"{name}.wav", 3, sample)
    meta = {"title": "Weekly sync", "startedAt": "2026-12-01T10:00:00Z", "language": "auto"}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def command(folder: Path, name: str = "transcribe") -> list[str]:
    return [sys.executable, "-c", "from minutes.cli import app; app()", name, str(folder)]


def transcribe(folder: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command(folder), env=env, capture_output=True, text=True, timeout=60)


def test_transcribes_and_deletes_the_audio(tmp_path: Path, env: dict[str, str]) -> None:
    folder = meeting(tmp_path)
    done = transcribe(folder, env)
    assert done.returncode == 0, done.stdout + done.stderr
    lines = done.stdout.splitlines()
    assert lines[-1] == "STATUS Done"
    assert "STATUS Separating voices (2/2)" in lines
    _, _, turns = decode_transcript((folder / "transcript.md").read_text(encoding="utf-8"))
    assert turns[0].text == "good morning"
    assert turns[1].text.startswith("hi there")
    assert not list(folder.rglob("*.wav"))
    assert [p.name for p in (folder / "audio" / "speakers").iterdir()] == ["turns.json"]


def test_keep_audio(tmp_path: Path, env: dict[str, str]) -> None:
    folder = meeting(tmp_path)
    assert transcribe(folder, {**env, "MINUTES_KEEP_AUDIO": "1"}).returncode == 0
    assert len(list(folder.glob("audio/*.wav"))) == 4


def test_an_error_is_the_last_line(tmp_path: Path, env: dict[str, str]) -> None:
    folder = meeting(tmp_path)
    models = Path(env["HOME"], "Library", "Application Support", "Minutes", "models")
    (models / "ggml-silero-v5.1.2.bin").unlink()
    done = transcribe(folder, env)
    assert done.returncode == 1
    last = done.stdout.splitlines()[-1]
    assert last.startswith("Missing Whisper model ") and last.endswith(" — run setup.sh")
    assert not (folder / "transcript.md").exists()


def test_an_odd_file_is_named_on_the_last_line(tmp_path: Path, env: dict[str, str]) -> None:
    folder = meeting(tmp_path)
    (folder / "meta.json").write_text('{"title": "x", "startedAt": "2026-12-01T10:00:00Z"}')
    done = transcribe(folder, {**env, "MINUTES_KEEP_AUDIO": "1"})
    assert done.returncode == 1
    last = done.stdout.splitlines()[-1]
    assert "language" in last and "Field required" in last and "pydantic.dev" not in last


def assert_consistent(folder: Path) -> None:
    """What any run, cancelled anywhere, may leave: whole files only."""
    assert not [p for p in folder.rglob("*") if p.name.endswith(".tmp")]
    for wav in folder.rglob("*.wav"):
        with wave.open(str(wav)) as w:
            assert w.getnframes() == 3 * RATE
    transcript = folder / "transcript.md"
    if transcript.exists():
        decode_transcript(transcript.read_text(encoding="utf-8"))
    else:
        # Audio goes only after the transcript is written.
        assert len(list(folder.glob("audio/*.wav"))) == 4


@pytest.mark.parametrize(
    ("after", "hang", "sample"),
    [
        ("STATUS Removing speaker echo", None, 0),
        ("STATUS Finding speech (1/4)", "whisper-vad-speech-segments", 0),
        ("STATUS Transcribing", "whisper-cli", 0),
        # Loud files are separated while Whisper runs, silent ones after it.
        ("STATUS Finding speech (1/4)", "speech", 9_000),
        ("STATUS Separating voices", "speech", 9_000),
        # By then the samples of each voice are in the temp folder.
        ("STATUS Separating voices", "speech embed-speaker", 9_000),
        ("STATUS Separating voices (1/2)", "speech", 0),
        ("STATUS Merging transcript", None, 0),
        ("STATUS Deleting audio", None, 0),
    ],
)
def test_sigterm_at_any_step_leaves_a_folder_a_second_run_completes(
    tmp_path: Path, env: dict[str, str], after: str, hang: str | None, sample: int
) -> None:
    folder = meeting(tmp_path, sample)
    mark = tmp_path / "hanging"
    temp = tmp_path / "temp"
    temp.mkdir()
    hang_env = {
        **env,
        "FAKE_HANG": hang or "",
        "FAKE_HANG_MARK": str(mark),
        "TMPDIR": str(temp),
    }
    # Its own process group, cancelled as the app's Cancel does.
    with subprocess.Popen(
        command(folder),
        env=hang_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    ) as job:
        assert job.stdout is not None
        for line in job.stdout:
            if line.startswith(after):
                break
        else:
            pytest.fail(f"the job never printed {after!r}")
        if hang:
            while not mark.exists():
                assert job.poll() is None
                time.sleep(0.01)
        try:
            os.killpg(job.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass  # it finished first: a run that completed must be consistent too
        code = job.wait(timeout=30)
    if hang:
        assert code == 143  # stopped mid-step, not finished
    assert_consistent(folder)
    assert not list(temp.iterdir())  # no recording of anyone is left behind
    # A killed speech is not taken for a file with nobody in it.
    if hang and hang.startswith("speech"):
        assert not list(folder.glob("audio/speakers/them.*.json"))
    if not list(folder.glob("audio/*.wav")):
        # The signal landed after the recordings were deleted: the transcript is
        # final and a second run has no audio to work on (it says so and exits 1).
        assert (folder / "transcript.md").exists()
        return

    done = transcribe(folder, env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (folder / "transcript.md").exists()
    assert not list(folder.rglob("*.wav"))


@pytest.mark.parametrize("hang", ["whisper-cli", "speech", "speech embed-speaker"])
def test_a_cancelled_transcribe_ahead_leaves_the_file_for_the_job(
    tmp_path: Path, env: dict[str, str], hang: str
) -> None:
    folder = meeting(tmp_path, sample=9_000)
    mark, temp = tmp_path / "hanging", tmp_path / "temp"
    temp.mkdir()
    hang_env = {**env, "FAKE_HANG": hang, "FAKE_HANG_MARK": str(mark), "TMPDIR": str(temp)}
    with subprocess.Popen(
        command(folder, "transcribe-ahead"),
        env=hang_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as job:
        while not mark.exists():
            assert job.poll() is None
            time.sleep(0.01)
        os.killpg(job.pid, signal.SIGTERM)
        assert job.wait(timeout=30) == 143
    assert_consistent(folder)
    assert not list(temp.iterdir())
    assert not list(folder.glob("audio/speakers/them.*.json"))
    assert (folder / "audio" / "ahead.json").exists() == (hang != "whisper-cli")
    assert transcribe(folder, env).returncode == 0
    assert (folder / "transcript.md").exists()


def test_transcribe_ahead_says_what_it_did(tmp_path: Path, env: dict[str, str]) -> None:
    folder = meeting(tmp_path, sample=9_000)
    last = []
    for _ in range(2):
        done = subprocess.run(
            command(folder, "transcribe-ahead"), env=env, capture_output=True, text=True, timeout=60
        )
        assert done.returncode == 0, done.stdout + done.stderr
        last.append(done.stdout.splitlines()[-1])
    # The microphone's own comes when speexdsp is there to clean it.
    assert last[0] == "AHEAD them.0.wav" and last[1] in ("AHEAD me.0.wav", "AHEAD none")
    assert not (folder / "transcript.md").exists()
