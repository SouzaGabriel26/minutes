"""`MeetingRepository` over today's on-disk layout, one folder per meeting:

    <root>/<id>/meta.json, notes.md, transcript.md, summary.md (+ summary.json), speakers.json,
                type.json
    <root>/<id>/audio/<me|them>.<offset-ms>.wav (+ .json from Whisper, or .wav.broken)
    <root>/<id>/audio/ahead.json (what was transcribed during the recording)
    <root>/<id>/audio/original/<me|them>.<offset-ms>.wav (recordings echo removal replaced)
    <root>/<id>/audio/speakers/turns.json, them.<offset-ms>.json (voice separation's cache)

Reads match MeetingStore.swift and the scripts; writes go to a hidden temp
name in the same folder and are renamed into place, as merge.py and aec.py do,
so a job cancelled mid-write never leaves a partial file behind.
"""

import os
import shutil
from collections.abc import Callable
from pathlib import Path

from minutes.domain.ahead import HeardAhead
from minutes.domain.audio import AudioChunk
from minutes.domain.meeting_type import MeetingType
from minutes.domain.speakers import SpeakerName
from minutes.domain.summary import StructuredSummary, Summary
from minutes.domain.transcript import ChunkTranscript, Turn, VoiceTurn
from minutes.domain.voices import ChunkVoices
from minutes.formats.ahead_json import decode_ahead, encode_ahead
from minutes.formats.audio_names import chunk_sort_key, chunk_stem, parse_chunk_filename
from minutes.formats.meta_json import decode_meta
from minutes.formats.notes_md import decode_notes
from minutes.formats.speaker_cache_json import decode_speaker_cache, encode_speaker_cache
from minutes.formats.speakers_json import decode_speaker_names, encode_speaker_names
from minutes.formats.summary_json import decode_summary, encode_summary
from minutes.formats.transcript_md import decode_transcript, encode_transcript
from minutes.formats.turns_json import decode_turns, encode_turns
from minutes.formats.type_json import decode_type, encode_type
from minutes.formats.whisper_json import decode_whisper, encode_whisper
from minutes.ports.repository import MeetingEntry, MeetingId, MeetingNotFoundError, StoredMeeting

META = "meta.json"
NOTES = "notes.md"
TRANSCRIPT = "transcript.md"
SUMMARY = "summary.md"
# What summary.md was rendered from (Phase 2). Only search reads it: the app and
# `load` read summary.md alone.
SUMMARY_JSON = "summary.json"
# Names laid over the transcript's labels, by `minutes summarize` and the app.
SPEAKER_NAMES = "speakers.json"
# What kind of meeting it was, by `minutes summarize`.
TYPE = "type.json"
AUDIO = "audio"
AHEAD = Path(AUDIO, "ahead.json")  # not a chunk's name, so `transcribed_chunks` skips it
ORIGINALS = "original"  # under audio/; the *.wav globs and `_scan_audio` skip folders
SPEAKERS = Path(AUDIO, "speakers")  # outside the audio/*.json and *.wav globs
TURNS = SPEAKERS / "turns.json"
BROKEN_SUFFIX = ".wav.broken"  # repair_wav.py's name for a chunk it couldn't read


def write_atomically(path: Path, text: str) -> None:
    """Write `text` to `path` through a temp file, see `replace_atomically`."""
    replace_atomically(path, lambda temp: temp.write_text(text, encoding="utf-8"))


def replace_atomically(path: Path, write: Callable[[Path], None]) -> None:
    """`write(.<name>.tmp)` next to `path`, then rename it over `path`.

    The leading dot keeps the temp out of the app's listing (`skipsHiddenFiles`)
    and the `.tmp` suffix keeps it out of the scripts' `*.wav`/`*.json` globs.
    `os.replace` is atomic within one filesystem, which a sibling temp guarantees."""
    temp = _temp_for(path)
    try:
        write(temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)  # only still there if the write or rename failed


def _temp_for(path: Path) -> Path:
    return path.with_name(f".{path.name}.tmp")


class LocalFolderRepository:
    """Implements `minutes.ports.repository.MeetingRepository` (structurally,
    no inheritance) over a recordings folder such as the checkout's `recordings/`."""

    def __init__(self, root: Path) -> None:
        self.root = root

    # --- reading ---

    def list_meetings(self) -> list[MeetingEntry]:
        """Like MeetingStore.refresh: every non-hidden folder with a meta.json."""
        entries: list[MeetingEntry] = []
        for folder in self.root.iterdir() if self.root.is_dir() else ():
            if folder.name.startswith(".") or not (folder / META).is_file():
                continue
            try:
                entries.append(MeetingEntry(folder.name, decode_meta(_read(folder / META))))
            except (ValueError, OSError) as error:
                entries.append(MeetingEntry(folder.name, None, f"{META}: {error}"))
        return sorted(entries, key=_listing_order)

    def load(self, meeting_id: MeetingId) -> StoredMeeting:
        folder = self._folder(meeting_id)
        meeting = decode_meta(_read(folder / META))
        audio, broken = self._scan_audio(folder / AUDIO)

        notes_text = _read_optional(folder / NOTES)
        transcript_text = _read_optional(folder / TRANSCRIPT)
        summary_text = _read_optional(folder / SUMMARY)
        return StoredMeeting(
            id=meeting_id,
            meeting=meeting,
            audio=audio,
            broken_audio=broken,
            notes=None if notes_text is None else tuple(decode_notes(notes_text)[1]),
            # Legacy `Me` lines decode to Speaker.you(), see transcript_md.
            transcript=(
                None if transcript_text is None else tuple(decode_transcript(transcript_text)[2])
            ),
            summary=None if summary_text is None else Summary(summary_text),
        )

    def audio_path(self, meeting_id: MeetingId, chunk: AudioChunk) -> Path:
        return self._folder(meeting_id) / AUDIO / f"{chunk_stem(chunk)}.wav"

    def load_chunk_transcript(
        self, meeting_id: MeetingId, chunk: AudioChunk
    ) -> ChunkTranscript | None:
        text = _read_optional(self._chunk_json(meeting_id, chunk))
        return None if text is None else decode_whisper(text, chunk)

    def transcribed_chunks(self, meeting_id: MeetingId) -> tuple[AudioChunk, ...]:
        audio = self._folder(meeting_id) / AUDIO
        chunks = []
        for path in audio.glob("*.json") if audio.is_dir() else ():
            try:
                chunks.append(parse_chunk_filename(path.name))
            except ValueError:
                continue  # not Whisper output (a hidden temp has a .tmp suffix anyway)
        return tuple(sorted(chunks, key=chunk_sort_key))

    def load_heard_ahead(self, meeting_id: MeetingId) -> HeardAhead | None:
        text = _read_optional(self._folder(meeting_id) / AHEAD)
        return None if text is None else decode_ahead(text)

    def load_voice_turns(self, meeting_id: MeetingId) -> list[VoiceTurn] | None:
        text = _read_optional(self._folder(meeting_id) / TURNS)
        return None if text is None else decode_turns(text)

    def load_structured_summary(self, meeting_id: MeetingId) -> StructuredSummary | None:
        text = _read_optional(self._folder(meeting_id) / SUMMARY_JSON)
        return None if text is None else decode_summary(text)

    def load_speaker_names(self, meeting_id: MeetingId) -> tuple[SpeakerName, ...]:
        text = _read_optional(self._folder(meeting_id) / SPEAKER_NAMES)
        return () if text is None else decode_speaker_names(text)

    def save_speaker_names(self, meeting_id: MeetingId, names: tuple[SpeakerName, ...]) -> None:
        write_atomically(self._folder(meeting_id) / SPEAKER_NAMES, encode_speaker_names(names))

    def load_type(self, meeting_id: MeetingId) -> MeetingType | None:
        text = _read_optional(self._folder(meeting_id) / TYPE)
        return None if text is None else decode_type(text)

    def save_type(self, meeting_id: MeetingId, type: MeetingType) -> None:
        write_atomically(self._folder(meeting_id) / TYPE, encode_type(type))

    def load_speaker_cache(self, meeting_id: MeetingId, chunk: AudioChunk) -> ChunkVoices | None:
        text = _read_optional(self._speaker_cache(meeting_id, chunk))
        return None if text is None else decode_speaker_cache(text)

    def audio_chunks(self, meeting_id: MeetingId) -> tuple[AudioChunk, ...]:
        return self._scan_audio(self._folder(meeting_id) / AUDIO)[0]

    def original_audio_path(self, meeting_id: MeetingId, chunk: AudioChunk) -> Path | None:
        path = self._original(meeting_id, chunk)
        return path if path.exists() else None

    # --- writing ---

    def set_aside_broken_audio(self, meeting_id: MeetingId, chunk: AudioChunk) -> None:
        path = self.audio_path(meeting_id, chunk)
        path.rename(path.with_name(path.name + ".broken"))

    def keep_original_audio(self, meeting_id: MeetingId, chunk: AudioChunk) -> None:
        original = self._original(meeting_id, chunk)
        original.parent.mkdir(exist_ok=True)
        source = self.audio_path(meeting_id, chunk)
        replace_atomically(original, lambda temp: shutil.copyfile(source, temp))

    def restore_original_audio(self, meeting_id: MeetingId, chunk: AudioChunk) -> None:
        # A rename within audio/, so atomic: the chunk is the processed or the
        # original audio, never a mix.
        os.replace(self._original(meeting_id, chunk), self.audio_path(meeting_id, chunk))

    def replace_audio(
        self, meeting_id: MeetingId, chunk: AudioChunk, write: Callable[[Path], None]
    ) -> None:
        replace_atomically(self.audio_path(meeting_id, chunk), write)

    def discard_audio_temps(self, meeting_id: MeetingId) -> None:
        audio = self._folder(meeting_id) / AUDIO
        for stale in [*audio.glob(".*.wav.tmp"), *(audio / ORIGINALS).glob(".*.wav.tmp")]:
            stale.unlink()

    def legacy_audio(self, meeting_id: MeetingId) -> tuple[tuple[AudioChunk, Path], ...]:
        audio = self._folder(meeting_id) / AUDIO
        found = []
        for path in audio.glob("*.caf") if audio.is_dir() else ():
            try:
                found.append((parse_chunk_filename(f"{path.stem}.wav"), path))
            except ValueError:
                continue  # not a name the app wrote
        return tuple(sorted(found, key=lambda f: chunk_sort_key(f[0])))

    def delete_legacy_audio(self, meeting_id: MeetingId, chunk: AudioChunk) -> None:
        (self._folder(meeting_id) / AUDIO / f"{chunk_stem(chunk)}.caf").unlink()

    def delete_audio(self, meeting_id: MeetingId) -> None:
        # transcribe.sh's order: recordings, originals, then the voiceprints.
        audio = self._folder(meeting_id) / AUDIO
        for path in [*audio.glob("*.wav"), *audio.glob(f"*{BROKEN_SUFFIX}")]:
            path.unlink(missing_ok=True)
        shutil.rmtree(audio / ORIGINALS, ignore_errors=True)
        for path in (self._folder(meeting_id) / SPEAKERS).glob("them.*"):
            path.unlink(missing_ok=True)

    def save_chunk_transcript(
        self, meeting_id: MeetingId, chunk: AudioChunk, transcript: ChunkTranscript
    ) -> None:
        write_atomically(self._chunk_json(meeting_id, chunk), encode_whisper(transcript, chunk))

    def save_heard_ahead(self, meeting_id: MeetingId, ahead: HeardAhead) -> None:
        write_atomically(self._folder(meeting_id) / AHEAD, encode_ahead(ahead))

    def delete_heard_ahead(self, meeting_id: MeetingId) -> None:
        (self._folder(meeting_id) / AHEAD).unlink(missing_ok=True)

    def save_voice_turns(self, meeting_id: MeetingId, turns: list[VoiceTurn]) -> None:
        path = self._folder(meeting_id) / TURNS
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomically(path, encode_turns(turns))

    def save_speaker_cache(
        self, meeting_id: MeetingId, chunk: AudioChunk, voices: ChunkVoices
    ) -> None:
        path = self._speaker_cache(meeting_id, chunk)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomically(path, encode_speaker_cache(voices))

    def save_transcript(self, meeting_id: MeetingId, turns: list[Turn]) -> None:
        folder = self._folder(meeting_id)
        meeting = decode_meta(_read(folder / META))
        write_atomically(
            folder / TRANSCRIPT, encode_transcript(meeting.title, meeting.started_at, turns)
        )

    def save_summary(self, meeting_id: MeetingId, summary: Summary) -> None:
        """summary.json first, then summary.md, each atomic: a cancel between the two
        leaves the new JSON next to the old Markdown, never a half-written file. A
        free-form summary removes the JSON of an earlier structured one."""
        folder = self._folder(meeting_id)
        if summary.structured is None:
            (folder / SUMMARY_JSON).unlink(missing_ok=True)
        else:
            write_atomically(folder / SUMMARY_JSON, encode_summary(summary.structured))
        write_atomically(folder / SUMMARY, summary.markdown)

    # --- helpers ---

    def _folder(self, meeting_id: MeetingId) -> Path:
        """The meeting's folder, refusing ids that would escape the root
        (`..`, `a/b`) or name a hidden folder the listing never returns."""
        if not meeting_id or meeting_id.startswith(".") or "/" in meeting_id or "\0" in meeting_id:
            raise MeetingNotFoundError(meeting_id)
        folder = self.root / meeting_id
        if not (folder / META).is_file():
            raise MeetingNotFoundError(meeting_id)
        return folder

    def _original(self, meeting_id: MeetingId, chunk: AudioChunk) -> Path:
        return self._folder(meeting_id) / AUDIO / ORIGINALS / f"{chunk_stem(chunk)}.wav"

    def _speaker_cache(self, meeting_id: MeetingId, chunk: AudioChunk) -> Path:
        return self._folder(meeting_id) / SPEAKERS / f"{chunk_stem(chunk)}.json"

    def _chunk_json(self, meeting_id: MeetingId, chunk: AudioChunk) -> Path:
        return self._folder(meeting_id) / AUDIO / f"{chunk_stem(chunk)}.json"

    @staticmethod
    def _scan_audio(audio: Path) -> tuple[tuple[AudioChunk, ...], tuple[str, ...]]:
        """Finished `*.wav` chunks sorted by channel and numeric offset, plus the
        `*.wav.broken` names. Everything else (Whisper `.json`, aec.py's
        `original/`, hidden temps) is not an audio chunk and is skipped."""
        if not audio.is_dir():  # deleted after transcription, or never recorded
            return (), ()
        chunks: list[AudioChunk] = []
        broken: list[str] = []
        for path in audio.iterdir():
            if not path.is_file() or path.name.startswith("."):
                continue
            if path.name.endswith(BROKEN_SUFFIX):
                broken.append(path.name)
            elif path.suffix == ".wav":
                try:
                    chunks.append(parse_chunk_filename(path.name))
                except ValueError:
                    continue  # a stray .wav the app did not write; the scripts would crash on it
        chunks.sort(key=chunk_sort_key)
        broken.sort()
        return tuple(chunks), tuple(broken)


def _listing_order(entry: MeetingEntry) -> tuple[bool, float, str]:
    """Newest first, unreadable meta.json last (MeetingStore uses .distantPast), then by id."""
    if entry.meeting is None:
        return (True, 0.0, entry.id)
    return (False, -entry.meeting.started_at.timestamp(), entry.id)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _read_optional(path: Path) -> str | None:
    try:
        return _read(path)
    except FileNotFoundError:
        return None
