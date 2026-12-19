"""Renders a fixture script into a meeting folder that looks like the app recorded it.

Each turn is spoken by its participant's voice and placed on one timeline. The
"You" participant goes to the microphone channel, everyone else to the system
audio channel, and both are written as the app writes them:
`audio/<me|them>.<offset-ms>.wav`, 16 kHz mono 16-bit, cut about every 5 minutes.
Next to the audio go `meta.json`, `notes.md` (the script's notes, at the time of
their turn) and `script.json`: the script with the true start and end of every
turn, the ground truth for this rendering.

Two variants:
- headset: the mic hears only "You";
- speakers: the mic also hears the system audio, delayed and attenuated, so the
  echo canceller (`audio_prep/echo.py`) has something to remove.

Turns marked `overlaps_previous` start before the previous turn ends (crosstalk).
Pauses between turns are pseudo-random from a fixed seed, so one machine always
renders the same timeline.

A case can make the recording harder (`Conditions`): interruptions that reach
further back, and a call line that degrades the other side's audio the way a
video call or a phone bridge does (background noise at the far end, a narrow
band with 8-bit companding, lost packets) before it reaches the speakers.
"""

import math
import random
import shutil
import wave
from array import array
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from enum import StrEnum
from pathlib import Path

from minutes.domain.audio import AudioChunk, Channel
from minutes.domain.meeting import Meeting
from minutes.domain.script import MeetingScript, ScriptTurn
from minutes.domain.transcript import Note
from minutes.formats.audio_names import chunk_stem
from minutes.formats.meta_json import encode_meta
from minutes.formats.notes_md import encode_notes
from minutes.formats.script_json import encode_script
from minutes.ports.speech import SAMPLE_RATE, SpeechSynthesizer, Voice

SAMPLES_PER_MS = SAMPLE_RATE // 1000

LEAD_IN_MS = 1_500  # silence before the first turn, like the seconds after pressing Record
TAIL_MS = 2_000  # silence after the last turn, before Stop
PAUSE_MS = (250, 900)  # pause between turns, drawn per turn
# An interruption starts this long before the previous turn ends, but never in its
# first MIN_HEARD_MS, so the interrupted speaker is heard first.
OVERLAP_MS = 1_500
MIN_HEARD_MS = 600
CHUNK_MS = 300_000  # the app's default chunk length (`chunkSeconds` in AudioWriter.swift)
# Speakers variant: what a laptop mic picks up from its own speakers. Echo removal looks
# for delays up to 2 s and gives up on echo quieter than about -50 dBFS.
ECHO_DELAY_MS = 80
ECHO_GAIN = 0.3
# A real mic is never digitally silent; echo removal measures echo against its noise floor.
MIC_NOISE_RMS = 30
# `say` pads its output with near-silence; trimmed so turn times are when speech is heard.
SILENCE_LEVEL = 100

START_TIME = time(14, 0, tzinfo=UTC)  # meta.json's startedAt, on the script's date

# Novelty and sound-effect voices that ship with macOS: not speech a meeting would have.
_NOVELTY = {
    "Albert", "Bad News", "Bahh", "Bells", "Boing", "Bubbles", "Cellos", "Good News",
    "Jester", "Organ", "Superstar", "Trinoids", "Whisper", "Wobble", "Zarvox",
}  # fmt: skip
# Tried first, in this order: the clearest built-in voices of each language. The rest
# of the installed voices for the language follow, the scripts' own accent first
# (Brazilian Portuguese, US English), then by name.
PREFERRED: dict[str, tuple[str, ...]] = {
    "pt": ("Luciana", "Felipe"),
    "en": ("Samantha", "Daniel", "Karen", "Moira", "Rishi", "Tessa", "Fred"),
}
HOME_LOCALE = {"pt": "pt_BR", "en": "en_US"}


class Variant(StrEnum):
    HEADSET = "headset"
    SPEAKERS = "speakers"


@dataclass(frozen=True, slots=True)
class CallLine:
    """What the call does to the other side's audio, on the system audio channel.
    The default is a clean line, as rendered before these conditions existed."""

    # Steady background noise at the far end (room, fan, street), under the voices.
    noise_rms: int = 0
    # Telephone-like band (about 300 Hz to 4 kHz) and 8-bit mu-law at 8 kHz (G.711).
    narrowband: bool = False
    # Share of 20 ms packets lost and not concealed: a gap of silence each.
    loss: float = 0.0

    def __post_init__(self) -> None:
        if self.noise_rms < 0 or not 0.0 <= self.loss < 1.0:
            raise ValueError(f"invalid call line: {self}")

    @property
    def clean(self) -> bool:
        return self == CallLine()


@dataclass(frozen=True, slots=True)
class Conditions:
    """How hard a case's recording is, on top of its script."""

    overlap_ms: int = OVERLAP_MS  # how far back an interruption starts
    line: CallLine = CallLine()


class RenderError(RuntimeError):
    """The script cannot be rendered with what is installed (not enough voices)."""


@dataclass(frozen=True, slots=True)
class RenderedMeeting:
    script: MeetingScript  # turns carry start_ms and end_ms
    meeting: Meeting
    notes: tuple[Note, ...]
    voices: dict[str, Voice]  # participant id -> voice
    audio: dict[Channel, array]  # whole-meeting samples per channel, same length


def assign_voices(script: MeetingScript, installed: Iterable[Voice]) -> dict[str, Voice]:
    """A different voice per participant, in participant order, from the voices of
    the script's language. Variants of one voice (`Eddy (English (US))` and
    `Eddy (English (UK))`) count as one, since they sound alike."""
    candidates = [
        v
        for v in installed
        if v.locale.split("_")[0] == script.language and _base(v.name) not in _NOVELTY
    ]
    preferred = PREFERRED.get(script.language, ())
    rank = {name: i for i, name in enumerate(preferred)}
    home = HOME_LOCALE.get(script.language)
    candidates.sort(key=lambda v: (rank.get(_base(v.name), len(rank)), v.locale != home, v.name))
    picked: list[Voice] = []
    for voice in candidates:
        if all(_base(voice.name) != _base(p.name) for p in picked):
            picked.append(voice)
    if len(picked) < len(script.participants):
        raise RenderError(
            f"{script.id}: needs {len(script.participants)} {script.language} voices, "
            f"found {len(picked)} ({', '.join(v.name for v in picked) or 'none'}); "
            "add voices in System Settings > Accessibility > Spoken Content"
        )
    return {p.id: v for p, v in zip(script.participants, picked, strict=False)}


def trim(samples: array, level: int = SILENCE_LEVEL) -> array:
    first = next((i for i, s in enumerate(samples) if abs(s) > level), None)
    if first is None:
        return array("h")
    last = next(i for i in range(len(samples) - 1, -1, -1) if abs(samples[i]) > level)
    return samples[first : last + 1]


def place_turns(
    turns: tuple[ScriptTurn, ...],
    durations_ms: list[int],
    seed: int = 0,
    overlap_ms: int = OVERLAP_MS,
) -> tuple[ScriptTurn, ...]:
    """Start and end of every turn on the meeting timeline. A turn waits for
    everyone to finish, unless it overlaps the previous one."""
    rng = random.Random(seed)
    placed: list[ScriptTurn] = []
    busy_until = LEAD_IN_MS  # end of the last sound so far
    for turn, duration in zip(turns, durations_ms, strict=True):
        if turn.overlaps_previous and placed:
            prev = placed[-1]
            assert prev.start_ms is not None and prev.end_ms is not None
            start = max(prev.start_ms + MIN_HEARD_MS, prev.end_ms - overlap_ms)
            start = min(start, prev.end_ms)  # a very short previous turn: start as it ends
        else:
            start = busy_until + (rng.randint(*PAUSE_MS) if placed else 0)
        placed.append(replace(turn, start_ms=start, end_ms=start + duration))
        busy_until = max(busy_until, start + duration)
    return tuple(placed)


def render(
    script: MeetingScript,
    synth: SpeechSynthesizer,
    variant: Variant,
    *,
    voices: dict[str, Voice] | None = None,
    seed: int = 0,
    conditions: Conditions = Conditions(),
) -> RenderedMeeting:
    voices = voices or assign_voices(script, synth.voices())
    clips = [trim(synth.synthesize(t.text, voices[t.speaker])) for t in script.turns]
    durations = [len(c) // SAMPLES_PER_MS for c in clips]
    turns = place_turns(script.turns, durations, seed, conditions.overlap_ms)
    end_ms = max(t.end_ms or 0 for t in turns) + TAIL_MS
    total = end_ms * SAMPLES_PER_MS

    mix = {Channel.ME: array("i", bytes(4 * total)), Channel.THEM: array("i", bytes(4 * total))}
    for turn, clip in zip(turns, clips, strict=True):
        channel = Channel.ME if turn.speaker == script.you else Channel.THEM
        _add(mix[channel], clip, (turn.start_ms or 0) * SAMPLES_PER_MS)
    if not conditions.line.clean:
        # Before the echo: the laptop's speakers play what the call delivered.
        mix[Channel.THEM] = degrade(mix[Channel.THEM], conditions.line, seed)
    if variant is Variant.SPEAKERS:
        _add(mix[Channel.ME], mix[Channel.THEM], ECHO_DELAY_MS * SAMPLES_PER_MS, ECHO_GAIN)
    _add(mix[Channel.ME], _noise(total, seed), 0)

    started = datetime.combine(script.date, START_TIME)
    ended_at = {t.id: t.end_ms or 0 for t in turns}
    return RenderedMeeting(
        script=replace(script, turns=turns),
        meeting=Meeting(
            script.title,
            started,
            script.language,
            started + timedelta(milliseconds=end_ms),
            attendees_of(script),
        ),
        notes=tuple(Note(ended_at[n.after_turn], n.text) for n in script.notes),
        voices=voices,
        audio={channel: _clip16(samples) for channel, samples in mix.items()},
    )


def degrade(samples: array, line: CallLine, seed: int = 0) -> array:
    """The other side's audio as the call delivers it: far-end noise added, then
    the narrow band and companding, then lost packets. Same seed, same damage."""
    if line.noise_rms:
        _add(samples, _room_noise(len(samples), line.noise_rms, seed + 1), 0)
    out = _clip16(samples)
    if line.narrowband:
        out = _narrowband(out)
    if line.loss:
        out = _drop_packets(out, line.loss, seed + 2)
    return array("i", out)


def chunk_starts(spans_ms: list[tuple[int, int]], total_ms: int, chunk_ms: int) -> list[int]:
    """Where each audio file of a channel starts. Like the app, a cut that would
    fall inside speech waits for that speech to end, so no word is split."""
    starts = [0]
    while True:
        cut = starts[-1] + chunk_ms
        for start, end in spans_ms:
            if start < cut < end:
                cut = end
        if cut >= total_ms:
            return starts
        starts.append(cut)


def write_meeting(rendered: RenderedMeeting, folder: Path, chunk_ms: int = CHUNK_MS) -> None:
    """Writes the meeting folder, replacing any previous rendering. Built under a
    temporary name and renamed into place, so a killed run never leaves half a
    meeting that looks complete."""
    tmp = folder.with_name(f".{folder.name}.tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / "audio").mkdir(parents=True)
    script = rendered.script
    (tmp / "meta.json").write_text(encode_meta(rendered.meeting), encoding="utf-8")
    (tmp / "notes.md").write_text(
        encode_notes(script.title, list(rendered.notes)), encoding="utf-8"
    )
    (tmp / "script.json").write_text(encode_script(script), encoding="utf-8")

    # Cut both channels where nobody speaks: with speakers, the mic also hears the
    # other side, so its own turns alone would not tell where a pause is.
    spans = [(t.start_ms or 0, t.end_ms or 0) for t in script.turns]
    for channel, samples in rendered.audio.items():
        total_ms = len(samples) // SAMPLES_PER_MS
        starts = chunk_starts(spans, total_ms, chunk_ms)
        for start, end in zip(starts, [*starts[1:], total_ms], strict=True):
            name = f"{chunk_stem(AudioChunk(channel, start))}.wav"
            _write_wav(tmp / "audio" / name, samples[start * SAMPLES_PER_MS : end * SAMPLES_PER_MS])

    if folder.exists():
        shutil.rmtree(folder)
    tmp.rename(folder)


def attendees_of(script: MeetingScript) -> tuple[str, ...]:
    """Every participant's name, the person on the microphone first, as the user
    (or a calendar invite) would list them."""
    you = [p.name for p in script.participants if p.id == script.you]
    return (*you, *(p.name for p in script.participants if p.id != script.you))


def _base(voice_name: str) -> str:
    return voice_name.split(" (")[0]


def _add(into: array, samples: array, at: int, gain: float = 1.0) -> None:
    end = min(len(into), at + len(samples))
    if gain == 1.0:
        for i in range(at, end):
            into[i] += samples[i - at]
    else:
        for i in range(at, end):
            into[i] += int(samples[i - at] * gain)


def _noise(length: int, seed: int) -> array:
    """Low gaussian hiss. One second is drawn and repeated, which is cheap and still
    reads as a steady noise floor."""
    rng = random.Random(seed)
    second = array("h", (round(rng.gauss(0, MIC_NOISE_RMS)) for _ in range(SAMPLE_RATE)))
    return (second * (length // SAMPLE_RATE + 1))[:length]


# Room noise is drawn this long and repeated: long enough not to sound like a loop.
ROOM_NOISE_S = 7
PACKET_MS = 20  # a common audio packet length on calls (Opus, G.711)
_MU = 255


def _room_noise(length: int, rms: int, seed: int) -> array:
    """Gaussian noise through a one-pole low-pass: a rumble more than a hiss, like
    a fan or a room, at about `rms`."""
    rng = random.Random(seed)
    alpha = 0.2  # cutoff near 600 Hz at 16 kHz
    # The filter keeps about sqrt(alpha / (2 - alpha)) of white noise's level.
    gain = rms / (alpha / (2 - alpha)) ** 0.5
    level, block = 0.0, array("h")
    for _ in range(ROOM_NOISE_S * SAMPLE_RATE):
        level += alpha * (rng.gauss(0, gain) - level)
        block.append(max(-32768, min(32767, round(level))))
    return (block * (length // len(block) + 1))[:length]


def _narrowband(samples: array) -> array:
    """High-pass near 300 Hz, then down to 8 kHz (pairs averaged), each sample
    through 8-bit mu-law, and back to 16 kHz by linear interpolation."""
    out = array("h", bytes(2 * len(samples)))
    a = 0.89  # one-pole high-pass, cutoff near 300 Hz at 16 kHz
    prev_x = prev_y = 0.0
    held = 0
    for i in range(0, len(samples) - 1, 2):
        pair = 0.0
        for x in (samples[i], samples[i + 1]):
            prev_y = a * (prev_y + x - prev_x)
            prev_x = x
            pair += prev_y
        code = _mu_law(pair / 2)
        out[i] = (held + code) // 2
        out[i + 1] = code
        held = code
    return out


def _mu_law(x: float) -> int:
    """A sample through G.711-style mu-law: 256 levels, fine near silence and
    coarse when loud."""
    v = max(-1.0, min(1.0, x / 32768))
    sign = -1 if v < 0 else 1
    level = round(math.log1p(_MU * abs(v)) / math.log1p(_MU) * 127) / 127
    return max(-32768, min(32767, round(sign * math.expm1(level * math.log1p(_MU)) / _MU * 32768)))


def _drop_packets(samples: array, rate: float, seed: int) -> array:
    rng = random.Random(seed)
    size = PACKET_MS * SAMPLES_PER_MS
    out = array("h", samples)
    silence = array("h", bytes(2 * size))
    for start in range(0, len(out), size):
        if rng.random() < rate:
            end = min(len(out), start + size)
            out[start:end] = silence[: end - start]
    return out


def _clip16(samples: array) -> array:
    return array("h", (max(-32768, min(32767, s)) for s in samples))


def _write_wav(path: Path, samples: array) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(samples.tobytes())
