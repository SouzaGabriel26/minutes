"""Voice separation started while Whisper runs: same result, only sooner."""

import tempfile
import time
from pathlib import Path

import pytest

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.voices.ahead import VoicesAhead
from minutes.voices.stage import separate_voices
from test_voices_stage import DIARIZATION, PERSON, FakeSpeech, make_meeting, speech, write_wav


def run_ahead(root: Path, fake: FakeSpeech) -> LocalFolderRepository:
    repo = LocalFolderRepository(root)
    with VoicesAhead(repo, "m", speech(fake)) as ahead:
        ahead.start()
        ahead._thread.join()  # Whisper takes longer than the voices
    return repo


def test_the_voices_are_the_same_and_ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_meeting(tmp_path / "plain")
    plain = separate_voices(
        LocalFolderRepository(tmp_path / "plain"), "m", speech(FakeSpeech()), lambda _: None
    )
    make_meeting(tmp_path / "ahead")
    # Nobody was heard in this one, but it is not silent, so it is separated too.
    fake = FakeSpeech()
    monkeypatch.setitem(DIARIZATION, "them.750000", [(0.0, 20.0, 0)])
    monkeypatch.setitem(PERSON, ("them.750000", "0"), 3)
    repo = run_ahead(tmp_path / "ahead", fake)
    assert (tmp_path / "ahead/m/audio/speakers/them.750000.json").exists()
    after = FakeSpeech()
    assert separate_voices(repo, "m", speech(after), lambda _: None) == plain
    assert after.calls == []


def test_a_silent_file_is_left_alone(tmp_path: Path) -> None:
    folder = make_meeting(tmp_path)
    for wav in folder.glob("audio/them.*.wav"):
        wav.unlink()
    write_wav(folder / "audio" / "them.0.wav", 60)
    path = folder / "audio" / "them.0.wav"
    path.write_bytes(path.read_bytes()[:44] + bytes(60 * 16_000 * 2))
    fake = FakeSpeech()
    run_ahead(tmp_path, fake)
    assert fake.calls == []


@pytest.mark.parametrize("failing", ["them.0", "them.0.0"])
def test_a_failure_saves_nothing_and_is_met_again(tmp_path: Path, failing: str) -> None:
    make_meeting(tmp_path)
    repo = run_ahead(tmp_path, FakeSpeech({failing: "error"}))
    assert not (tmp_path / "m" / "audio" / "speakers").exists()
    lines: list[str] = []
    separate_voices(repo, "m", speech(FakeSpeech({failing: "error"})), lines.append)
    assert any("bad audio" in line for line in lines)


def test_a_cancel_before_it_runs_starts_nothing(tmp_path: Path) -> None:
    make_meeting(tmp_path)
    fake = FakeSpeech()
    with VoicesAhead(LocalFolderRepository(tmp_path), "m", speech(fake)) as ahead:
        pass
    ahead.start()  # it was only starting when the cancel came
    ahead._thread.join()
    assert fake.calls == []


def test_a_cancel_as_it_starts_leaves_no_temp_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_meeting(tmp_path / "meetings")
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    fake = FakeSpeech()
    ahead = VoicesAhead(LocalFolderRepository(tmp_path / "meetings"), "m", speech(fake))
    start = ahead._thread.start

    def cancelled_while_starting() -> None:
        start()
        while not list(temp.iterdir()):
            time.sleep(0.001)
        raise SystemExit(143)

    monkeypatch.setattr(ahead._thread, "start", cancelled_while_starting)
    with pytest.raises(SystemExit), ahead:
        ahead.start()
    assert list(temp.iterdir()) == []
