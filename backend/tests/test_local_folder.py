"""LocalFolderRepository on small hand-made meeting folders (never real recordings)."""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from minutes.adapters.local_folder import LocalFolderRepository, write_atomically
from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.meeting import Meeting
from minutes.domain.speaker import Speaker
from minutes.domain.summary import StructuredSummary, Summary
from minutes.domain.transcript import ChunkTranscript, Note, Segment, Turn, VoiceTurn
from minutes.formats.summary_json import decode_summary
from minutes.ports.repository import MeetingNotFoundError, MeetingRepository

START = datetime(2026, 11, 5, 17, 0, 0, tzinfo=UTC)
END = datetime(2026, 11, 5, 17, 45, 30, tzinfo=UTC)


def make_meeting(
    root: Path,
    name: str,
    *,
    started: str = "2026-11-05T17:00:00Z",
    ended: str | None = None,
    files: dict[str, str] | None = None,
) -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    meta = {"title": name, "startedAt": started, "language": "pt"}
    if ended is not None:
        meta["endedAt"] = ended
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    for relative, text in (files or {}).items():
        path = folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


@pytest.fixture
def repo(tmp_path: Path) -> LocalFolderRepository:
    return LocalFolderRepository(tmp_path)


def test_satisfies_the_protocol(repo: LocalFolderRepository) -> None:
    # Fails type checking (and documents intent) if a method drifts from the port.
    port: MeetingRepository = repo
    assert port.list_meetings() == []


# --- listing ---


def test_lists_newest_first_and_skips_folders_the_app_skips(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    make_meeting(tmp_path, "old", started="2026-11-01T09:00:00Z")
    make_meeting(tmp_path, "new", started="2026-11-05T17:00:00Z")
    make_meeting(tmp_path, ".hidden")
    (tmp_path / "no-meta").mkdir()
    (tmp_path / "stray.txt").write_text("x")

    assert [e.id for e in repo.list_meetings()] == ["new", "old"]


def test_missing_ended_at_is_listed(tmp_path: Path, repo: LocalFolderRepository) -> None:
    make_meeting(tmp_path, "crashed")
    make_meeting(tmp_path, "done", started="2026-11-04T17:00:00Z", ended="2026-11-04T17:45:30Z")

    entries = {e.id: e.meeting for e in repo.list_meetings()}
    assert entries["crashed"] == Meeting("crashed", START, "pt", None)
    assert entries["done"] is not None and entries["done"].ended_at is not None


def test_odd_meta_json_is_listed_last_with_its_error(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    make_meeting(tmp_path, "good")
    (tmp_path / "torn").mkdir()
    (tmp_path / "torn" / "meta.json").write_text('{"title": "x"')

    good, torn = repo.list_meetings()
    assert good.id == "good" and good.error is None
    assert torn.id == "torn" and torn.meeting is None
    assert torn.error is not None and torn.error.startswith("meta.json")


def test_missing_root_lists_nothing(tmp_path: Path) -> None:
    assert LocalFolderRepository(tmp_path / "nope").list_meetings() == []


# --- loading ---


def test_load_reads_every_file(tmp_path: Path, repo: LocalFolderRepository) -> None:
    make_meeting(
        tmp_path,
        "Weekly sync",
        ended="2026-11-05T17:45:30Z",
        files={
            "notes.md": "# Notes — Weekly sync\n\n- [00:01:05] ship it\n",
            "transcript.md": (
                "# Transcript — Weekly sync\n\nStarted: 2026-11-05T17:00:00Z\n\n"
                "**[00:00:01] You:** Oi\n\n**[00:00:04] Them (Speaker 2):** Olá\n"
            ),
            "summary.md": "## Summary\n\nShipped.\n",
        },
    )

    stored = repo.load("Weekly sync")
    assert stored.meeting == Meeting("Weekly sync", START, "pt", END)
    assert stored.notes == (Note(65_000, "ship it"),)
    assert stored.transcript == (
        Turn(1_000, Speaker.you(), "Oi"),
        Turn(4_000, Speaker.them(2), "Olá"),
    )
    assert stored.summary == Summary("## Summary\n\nShipped.\n")
    assert stored.audio == () and stored.broken_audio == ()


def test_load_before_any_processing(tmp_path: Path, repo: LocalFolderRepository) -> None:
    make_meeting(tmp_path, "fresh")
    stored = repo.load("fresh")
    assert (stored.notes, stored.transcript, stored.summary) == (None, None, None)


def test_audio_chunks_sort_by_numeric_offset_per_channel(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    names = ["them.95000.wav", "me.300000.wav", "them.5000.wav", "me.0.wav", "them.300000.wav"]
    make_meeting(tmp_path, "long", files={f"audio/{n}": "" for n in names})

    assert repo.load("long").audio == (
        AudioChunk(Channel.ME, 0),
        AudioChunk(Channel.ME, 300_000),
        AudioChunk(Channel.THEM, 5_000),
        AudioChunk(Channel.THEM, 95_000),
        AudioChunk(Channel.THEM, 300_000),
    )


def test_broken_and_non_chunk_audio_files_are_not_chunks(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    make_meeting(
        tmp_path,
        "crash",
        files={
            "audio/me.0.wav": "",
            "audio/me.0.json": '{"language": "pt", "transcription": []}',
            "audio/them.0.wav.broken": "",
            "audio/me.300000.wav.broken": "",
            "audio/.me.0.wav.tmp": "",  # aec.py temp left by a cancelled run
            "audio/original/me.0.wav": "",  # aec.py's backup of the raw mic
            "audio/speakers/turns.json": "[]",
            "audio/notes.wav": "",  # not a name the app writes
        },
    )

    stored = repo.load("crash")
    assert stored.audio == (AudioChunk(Channel.ME, 0),)
    assert stored.broken_audio == ("me.300000.wav.broken", "them.0.wav.broken")


def test_legacy_me_transcript_loads_as_you(tmp_path: Path, repo: LocalFolderRepository) -> None:
    make_meeting(
        tmp_path,
        "legacy",
        files={
            "transcript.md": (
                "# Transcript — legacy\n\nStarted: 2026-11-05T17:00:00Z\n\n"
                "**[00:00:01] Me:** Hello\n\n**[00:00:03] Them:** Hi\n"
            )
        },
    )

    assert repo.load("legacy").transcript == (
        Turn(1_000, Speaker.you(), "Hello"),
        Turn(3_000, Speaker.them(), "Hi"),
    )


def test_malformed_file_raises_value_error(tmp_path: Path, repo: LocalFolderRepository) -> None:
    make_meeting(tmp_path, "bad", files={"transcript.md": "not a transcript"})
    with pytest.raises(ValueError):
        repo.load("bad")


@pytest.mark.parametrize("meeting_id", ["missing", "no-meta", "", ".", "..", "../x", "a/b", ".h"])
def test_unknown_or_unsafe_ids_are_not_found(
    tmp_path: Path, repo: LocalFolderRepository, meeting_id: str
) -> None:
    (tmp_path / "no-meta").mkdir()
    make_meeting(tmp_path, ".h")
    make_meeting(tmp_path / "a", "b")
    with pytest.raises(MeetingNotFoundError):
        repo.load(meeting_id)


# --- writing ---


def test_save_transcript_uses_meta_header_and_reloads(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    folder = make_meeting(tmp_path, "m")
    turns = [Turn(1_000, Speaker.you(), "Oi"), Turn(2_000, Speaker.them(1), "Olá")]

    repo.save_transcript("m", turns)

    text = (folder / "transcript.md").read_text(encoding="utf-8")
    assert text.startswith("# Transcript — m\n\nStarted: 2026-11-05T17:00:00Z\n")
    assert repo.load("m").transcript == tuple(turns)
    assert sorted(p.name for p in folder.iterdir()) == ["meta.json", "transcript.md"]


def test_save_summary_round_trips(tmp_path: Path, repo: LocalFolderRepository) -> None:
    make_meeting(tmp_path, "m")
    repo.save_summary("m", Summary("## Resumo\n\nTudo certo.\n"))
    assert repo.load("m").summary == Summary("## Resumo\n\nTudo certo.\n")


def test_a_structured_summary_also_writes_summary_json(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    folder = make_meeting(tmp_path, "m")
    structured = StructuredSummary("m", "pt", "Tudo certo.", (), (), ())
    repo.save_summary("m", Summary("# m\n", structured))
    assert decode_summary((folder / "summary.json").read_text(encoding="utf-8")) == structured
    # load reads summary.md alone.
    assert repo.load("m").summary == Summary("# m\n")
    # A later free-form summary does not leave a JSON that no longer matches.
    repo.save_summary("m", Summary("# free\n"))
    assert sorted(p.name for p in folder.iterdir()) == ["meta.json", "summary.md"]


def test_chunk_transcript_round_trips_next_to_its_wav(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    folder = make_meeting(tmp_path, "m", files={"audio/them.300000.wav": ""})
    chunk = AudioChunk(Channel.THEM, 300_000)
    transcript = ChunkTranscript("pt", (Segment(Channel.THEM, 301_000, 302_500, " Olá"),))

    assert repo.load_chunk_transcript("m", chunk) is None
    repo.save_chunk_transcript("m", chunk, transcript)

    assert repo.audio_path("m", chunk) == folder / "audio" / "them.300000.wav"
    assert (folder / "audio" / "them.300000.json").is_file()
    assert repo.load_chunk_transcript("m", chunk) == transcript


def test_voice_turns_create_the_speakers_folder(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    folder = make_meeting(tmp_path, "m")
    turns = [VoiceTurn(0, 1_500, 1), VoiceTurn(1_500, 3_000, None)]

    assert repo.load_voice_turns("m") is None
    repo.save_voice_turns("m", turns)

    assert (folder / "audio" / "speakers" / "turns.json").is_file()
    assert repo.load_voice_turns("m") == turns


def test_saves_to_unknown_meeting_raise(repo: LocalFolderRepository) -> None:
    with pytest.raises(MeetingNotFoundError):
        repo.save_summary("missing", Summary("x"))


def test_write_atomically_keeps_the_old_file_when_the_rename_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "summary.md"
    target.write_text("old")

    def fail(src: str, dst: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        write_atomically(target, "new")

    assert target.read_text() == "old"
    assert list(tmp_path.iterdir()) == [target]  # no temp left behind


def test_write_atomically_replaces_and_leaves_no_temp(tmp_path: Path) -> None:
    target = tmp_path / "summary.md"
    target.write_text("old")
    write_atomically(target, "new")
    assert target.read_text() == "new"
    assert list(tmp_path.iterdir()) == [target]


# --- audio preparation ---

ME0 = AudioChunk(Channel.ME, 0)


def test_audio_is_kept_replaced_and_restored(tmp_path: Path, repo: LocalFolderRepository) -> None:
    folder = make_meeting(tmp_path, "m", files={"audio/me.0.wav": "recording"})
    chunk = folder / "audio" / "me.0.wav"
    assert repo.original_audio_path("m", ME0) is None

    repo.keep_original_audio("m", ME0)
    repo.replace_audio("m", ME0, lambda temp: temp.write_text("cleaned"))
    assert chunk.read_text() == "cleaned"
    kept = repo.original_audio_path("m", ME0)
    assert kept == folder / "audio" / "original" / "me.0.wav"
    assert kept.read_text() == "recording"
    # original/ is not a chunk, so it is never transcribed.
    assert repo.load("m").audio == repo.audio_chunks("m") == (ME0,)

    repo.restore_original_audio("m", ME0)
    assert chunk.read_text() == "recording"
    assert repo.original_audio_path("m", ME0) is None


def test_a_failed_audio_write_leaves_the_chunk_and_no_temp(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    folder = make_meeting(tmp_path, "m", files={"audio/me.0.wav": "recording"})

    def fail(temp: Path) -> None:
        temp.write_text("half")
        raise OSError("disk full")

    with pytest.raises(OSError):
        repo.replace_audio("m", ME0, fail)
    assert sorted(p.name for p in (folder / "audio").iterdir()) == ["me.0.wav"]
    assert (folder / "audio" / "me.0.wav").read_text() == "recording"


def test_broken_audio_is_set_aside_and_temps_discarded(
    tmp_path: Path, repo: LocalFolderRepository
) -> None:
    folder = make_meeting(
        tmp_path,
        "m",
        files={
            "audio/me.0.wav": "RIFF",
            "audio/.me.5000.wav.tmp": "partial",
            "audio/original/.me.5000.wav.tmp": "partial",
            "audio/.notes.md.tmp": "not audio: left alone",
        },
    )
    repo.set_aside_broken_audio("m", ME0)
    repo.discard_audio_temps("m")
    assert repo.load("m").broken_audio == ("me.0.wav.broken",)
    left = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())
    assert left == ["audio/.notes.md.tmp", "audio/me.0.wav.broken", "meta.json"]


def test_audio_chunks_ignore_the_other_files(tmp_path: Path, repo: LocalFolderRepository) -> None:
    make_meeting(tmp_path, "m", files={"audio/me.0.wav": "", "notes.md": "not the app's format"})
    with pytest.raises(ValueError):
        repo.load("m")
    assert repo.audio_chunks("m") == (ME0,)
