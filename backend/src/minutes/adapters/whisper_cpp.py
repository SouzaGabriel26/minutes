"""`ChunkTranscriber` over whisper.cpp's command-line tools, as `scripts/transcribe.py`
runs them (macOS in practice: setup.sh installs the tools and models).

1. Silero VAD (`whisper-vad-speech-segments`) finds where people speak in each chunk.
2. Nearby speech is grouped into clips of up to 28 s and sliced out (`transcription/clips.py`).
3. With `auto`, the language is detected once per channel on ~30 s of its longest clips.
4. One `whisper-cli` run per language transcribes the clips of every chunk (the
   app splits recordings into ~5 min files; loading the model for each one
   would add seconds per file), at most WHISPER_BATCH clips per run.
5. Each clip's segments are shifted back to meeting time.
"""

import os
import subprocess
import tempfile
import wave
from collections.abc import Callable, Sequence
from pathlib import Path

from minutes.adapters.claude_cli import find_executable
from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.transcript import ChunkTranscript, Segment
from minutes.formats.audio_names import chunk_stem
from minutes.formats.whisper_json import decode_whisper_cli
from minutes.ports.chunk_transcriber import ChunkAudio, Log, TranscribedChunk
from minutes.ports.transcriber import TranscriptionError
from minutes.transcription.clips import (
    Clip,
    fixed_clips,
    group_into_clips,
    language_sample,
    parse_detected_language,
    parse_speech_regions,
)

MODELS = Path.home() / "Library/Application Support/Minutes/models"
DEFAULT_MODEL = "ggml-large-v3-turbo-q5_0.bin"
VAD_MODEL = "ggml-silero-v5.1.2.bin"
# Clips per whisper-cli run: keeps the command line far below macOS's 1 MB ARG_MAX.
WHISPER_BATCH = 400
NICE = ["nice", "-n", "10"]  # a background job: the user's calls come first
THREADS = "4"
# No progress or log prints; not for language detection, whose result is one of those prints.
QUIET = ["-np"]
# A whisper-cli run over a long meeting takes minutes; the limit only stops a hung tool.
# `nice` execs the tool, so killing the child on timeout kills the tool itself.
DEFAULT_TIMEOUT_S = 3_600

Runner = Callable[..., subprocess.CompletedProcess[str]]


def default_model() -> Path:
    """`MINUTES_WHISPER_MODEL` overrides the model (`setup.sh` downloads the default)."""
    return Path(os.environ.get("MINUTES_WHISPER_MODEL", MODELS / DEFAULT_MODEL))


class WhisperCpp:
    """Implements `minutes.ports.chunk_transcriber.ChunkTranscriber`."""

    def __init__(
        self,
        model: Path | None = None,  # default: `default_model()`
        vad_model: Path = MODELS / VAD_MODEL,
        whisper_cli: str | None = None,  # default: found on PATH and Homebrew's folders
        vad_cli: str | None = None,
        run: Runner = subprocess.run,  # injected so tests never start Whisper
        timeout_s: float = DEFAULT_TIMEOUT_S,
        vad: bool = True,  # False: fixed windows instead, only to measure what VAD is worth
    ) -> None:
        self._model = model or default_model()
        self._vad_model = vad_model
        self._whisper = whisper_cli or find_executable("whisper-cli")
        self._vad = vad_cli or find_executable("whisper-vad-speech-segments")
        self._run = run
        self._timeout_s = timeout_s
        self._use_vad = vad

    @property
    def model(self) -> str:
        return self._model.name

    def transcribe(
        self, audio: Sequence[ChunkAudio], language: str, log: Log
    ) -> list[TranscribedChunk]:
        self.check_installed()
        with tempfile.TemporaryDirectory(prefix="minutes-") as tmp:
            work = Path(tmp)
            new = sum(item.heard is None for item in audio)
            found: list[tuple[ChunkAudio, list[Clip]]] = []
            for item in audio:
                if item.heard is not None:
                    found.append((item, [Clip(*c) for c in item.heard.clips]))
                    continue
                i = sum(done.heard is None for done, _ in found) + 1
                log(f"STATUS Finding speech ({i}/{new})")
                found.append((item, self._find_clips(item.path)))

            # Once per channel, from its longest clips across all chunks, so the
            # 5-minute split neither repeats the work nor flips the language mid-meeting.
            languages: dict[Channel, str] = {}
            for channel in sorted({item.chunk.channel for item in audio}):
                own = [(item, cs) for item, cs in found if item.chunk.channel == channel]
                languages[channel] = language
                # With nothing left to transcribe in it, nothing depends on the answer.
                if language == "auto" and any(cs and not item.settled for item, cs in own):
                    log(f"STATUS Detecting language ({channel.value})")
                    clips = [(item.path, c) for item, cs in own for c in cs]
                    languages[channel] = self._detect_language(clips, work)

            kept: dict[AudioChunk, TranscribedChunk] = {}
            sliced: dict[AudioChunk, list[Path]] = {}
            for item, clips in found:
                chunk = item.chunk
                language_held = item.settled or (
                    item.heard is not None
                    and item.heard.transcript.language == languages[chunk.channel]
                )
                if item.heard is not None and language_held:
                    kept[chunk] = item.heard
                    continue
                # Clips go to their own folder per chunk, so names never collide.
                out = work / chunk_stem(chunk)
                out.mkdir()
                sliced[chunk] = _slice_clips(item.path, clips, out)

            for lang in sorted(set(languages.values())):
                paths = [p for c, ps in sliced.items() if languages[c.channel] == lang for p in ps]
                if paths:
                    log(f"STATUS Transcribing {len(paths)} speech clips")
                    self._run_whisper(lang, paths)

            results = []
            for item, clips in found:
                chunk = item.chunk
                if chunk in kept:
                    results.append(kept[chunk])
                    continue
                segments = _read_segments(chunk, clips, sliced[chunk])
                transcript = ChunkTranscript(languages[chunk.channel], segments)
                spans = tuple((c.start_ms, c.end_ms) for c in clips)
                results.append(TranscribedChunk(chunk, transcript, spans))
            return results

    def check_installed(self) -> None:
        """Raises `TranscriptionError` naming the first missing tool or model."""
        for tool in (self._whisper, self._vad):
            if not Path(tool).is_absolute():
                raise TranscriptionError(f"Missing {tool} — run setup.sh")
        for model in (self._vad_model, self._model):
            if not model.exists():
                # Named, since MINUTES_WHISPER_MODEL can point at a file setup.sh never installs.
                raise TranscriptionError(f"Missing Whisper model {model} — run setup.sh")

    def _whisper_command(self) -> list[str]:
        return [*NICE, self._whisper, "-m", str(self._model), "-t", THREADS, "-mc", "0"]

    def _find_clips(self, wav: Path) -> list[Clip]:
        with wave.open(str(wav)) as w:
            duration_ms = w.getnframes() * 1000 // w.getframerate()
        # A file closed right after it started (Stop just after a 5-minute cut)
        # has no audio, and the VAD tool exits with an error on it.
        if not duration_ms:
            return []
        if not self._use_vad:
            return fixed_clips(duration_ms)
        command = [*NICE, self._vad, "-vm", str(self._vad_model), "-f", str(wav)]
        output = self._checked(command, wav.name).stdout
        return group_into_clips(parse_speech_regions(output), duration_ms)

    def _detect_language(self, clips: list[tuple[Path, Clip]], work: Path) -> str:
        sample = work / "language-sample.wav"
        with wave.open(str(sample), "wb") as out:
            for n, i in enumerate(language_sample([clip for _, clip in clips])):
                path, clip = clips[i]
                with wave.open(str(path)) as source:
                    if n == 0:
                        out.setparams(source.getparams())
                    out.writeframes(_read_clip(source, clip))
        # Not checked: a failed detection falls back to `auto`, as in transcribe.py.
        result = self._call([*self._whisper_command(), "-l", "auto", "-dl", "-f", str(sample)])
        return parse_detected_language(result.stdout + result.stderr)

    def _run_whisper(self, language: str, paths: list[Path]) -> None:
        for i in range(0, len(paths), WHISPER_BATCH):
            command = [*self._whisper_command(), *QUIET, "-l", language, "-oj"]
            for path in paths[i : i + WHISPER_BATCH]:
                command += ["-f", str(path)]
            self._checked(command, f"{len(paths[i : i + WHISPER_BATCH])} clips")

    def _call(self, command: list[str]) -> subprocess.CompletedProcess[str]:
        try:
            return self._run(command, capture_output=True, text=True, timeout=self._timeout_s)
        except subprocess.TimeoutExpired as e:
            tool = Path(command[len(NICE)]).name
            raise TranscriptionError(f"{tool}: no answer after {e.timeout:.0f} s") from e
        except OSError as e:
            raise TranscriptionError(f"cannot run {command[len(NICE)]}: {e}") from e

    def _checked(self, command: list[str], what: str) -> subprocess.CompletedProcess[str]:
        result = self._call(command)
        if result.returncode != 0:
            tool = Path(command[len(NICE)]).name
            tail = " ".join((result.stderr or result.stdout).strip().splitlines()[-3:])
            raise TranscriptionError(f"{tool} exited {result.returncode} on {what}: {tail}")
        return result


def _read_clip(source: wave.Wave_read, clip: Clip) -> bytes:
    rate = source.getframerate()
    source.setpos(clip.start_ms * rate // 1000)
    return source.readframes(clip.duration_ms * rate // 1000)


def _slice_clips(wav: Path, clips: list[Clip], out: Path) -> list[Path]:
    """Each clip as its own WAV with the source's parameters."""
    paths = []
    with wave.open(str(wav)) as source:
        params = source.getparams()
        for i, clip in enumerate(clips):
            frames = _read_clip(source, clip)
            path = out / f"clip{i:05d}.wav"
            with wave.open(str(path), "wb") as w:
                w.setparams(params)
                w.writeframes(frames)
            paths.append(path)
    return paths


def _read_segments(chunk: AudioChunk, clips: list[Clip], paths: list[Path]) -> tuple[Segment, ...]:
    """whisper-cli writes `<clip>.wav.json` next to each clip; its offsets are
    relative to the clip, so they are shifted by the clip's start and the chunk's
    offset. Whisper can cut a multi-byte character in two, hence `replace`."""
    segments = []
    for clip, path in zip(clips, paths, strict=True):
        output = Path(f"{path}.json")
        try:
            items = decode_whisper_cli(output.read_bytes().decode("utf-8", errors="replace"))
        except (OSError, ValueError) as e:
            raise TranscriptionError(f"{chunk_stem(chunk)}: no Whisper output: {e}") from e
        start = chunk.offset_ms + clip.start_ms
        segments += [Segment(chunk.channel, start + a, start + b, text) for a, b, text in items]
    return tuple(segments)
