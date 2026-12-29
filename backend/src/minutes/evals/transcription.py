"""The transcription eval: run a `Transcriber` on rendered fixtures and score
transcript.md against each fixture's script.json.

Per fixture: word error rate per channel ("You" is the microphone, "Them" the
system audio) and for both together, speaker attribution (`attribution.py`), and
processing time. Aggregates add up the counts of several fixtures, so a long
fixture weighs more than a short one.

Every fixture is transcribed several times. How far the runs drift apart is the
run-to-run variance, and it sets how much a later run may differ from the
baseline before it counts as a change (`tolerance`).
"""

import shutil
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path

from minutes.domain.evaluation import Metrics, Summary
from minutes.domain.script import MeetingScript
from minutes.domain.transcript import Turn
from minutes.evals.attribution import ERROR_CAUSES, Attribution, attribute
from minutes.evals.wer import WordErrors, word_errors
from minutes.fixtures.render import attendees_of
from minutes.formats.meta_json import decode_meta, encode_meta
from minutes.formats.script_json import decode_script
from minutes.formats.transcript_md import decode_transcript
from minutes.ports.transcriber import Transcriber

# Metric name -> True when higher is better.
HIGHER_IS_BETTER = {
    "wer": False,
    "wer_you": False,
    "wer_them": False,
    "speaker_accuracy": True,
    "side_accuracy": True,
    "word_speaker_accuracy": True,
    # Wrong turns by cause, as shares of all turns (`attribution.ERROR_CAUSES`).
    "missing_turn": False,
    "wrong_side": False,
    "shared_line": False,
    "split_voice": False,
    "merged_voices": False,
    "seconds": False,
    "realtime_factor": False,
}
# The smallest change that counts, whatever the measured variance: Whisper is
# close to deterministic, so two runs can agree exactly and a spread of 0 would
# flag every rounding difference. Absolute for rates; for time, a fraction of
# the reference, since timing depends on what else the machine is doing.
MIN_TOLERANCE = {
    "wer": 0.005,
    "wer_you": 0.005,
    "wer_them": 0.005,
    "speaker_accuracy": 0.02,
    "side_accuracy": 0.02,
    "word_speaker_accuracy": 0.01,  # thousands of words: steadier than turns
    **dict.fromkeys(ERROR_CAUSES, 0.02),
}
MIN_TIME_TOLERANCE = 0.25  # of the reference value, for seconds and realtime_factor
# And never below these, so a fixture that takes a second does not flag jitter.
MIN_TIME_FLOOR = {"seconds": 2.0, "realtime_factor": 0.02}

# What a rendered fixture folder holds before transcription. Anything else
# (transcript.md, Whisper JSON, voice caches) is a previous run's output.
_INPUTS = ("meta.json", "notes.md", "script.json")


@dataclass(frozen=True, slots=True)
class FixtureScore:
    you: WordErrors
    them: WordErrors
    attribution: Attribution
    seconds: float  # wall time of the transcriber
    audio_seconds: float  # meeting length

    @property
    def both(self) -> WordErrors:
        return self.you + self.them

    def metrics(self) -> Metrics:
        return {
            "wer": self.both.wer,
            "wer_you": self.you.wer,
            "wer_them": self.them.wer,
            "speaker_accuracy": self.attribution.accuracy,
            "side_accuracy": self.attribution.side_accuracy,
            "word_speaker_accuracy": self.attribution.word_accuracy,
            **_cause_rates(self.attribution.errors, self.attribution.turns),
            "seconds": self.seconds,
            "realtime_factor": self.seconds / self.audio_seconds if self.audio_seconds else 0.0,
        }


def _cause_rates(errors: dict[str, int], turns: int) -> Metrics:
    return {cause: errors.get(cause, 0) / turns if turns else 0.0 for cause in ERROR_CAUSES}


def score(
    script: MeetingScript, transcript: Sequence[Turn], seconds: float, audio_seconds: float
) -> FixtureScore:
    def said(you: bool) -> str:
        return " ".join(t.text for t in script.turns if (t.speaker == script.you) == you)

    def heard(you: bool) -> str:
        return " ".join(line.text for line in transcript if (line.speaker.side == "you") == you)

    return FixtureScore(
        you=word_errors(said(True), heard(True)),
        them=word_errors(said(False), heard(False)),
        attribution=attribute(script, transcript),
        seconds=seconds,
        audio_seconds=audio_seconds,
    )


def aggregate(scores: Iterable[FixtureScore]) -> Metrics:
    """Counts added up across fixtures, then turned into rates."""
    scores = list(scores)
    you = sum((s.you for s in scores), WordErrors(0))
    them = sum((s.them for s in scores), WordErrors(0))
    turns = sum(s.attribution.turns for s in scores)
    correct = sum(s.attribution.correct for s in scores)
    correct_side = sum(s.attribution.correct_side for s in scores)
    heard = sum(s.attribution.words for s in scores)
    correct_words = sum(s.attribution.correct_words for s in scores)
    errors = {c: sum(s.attribution.errors.get(c, 0) for s in scores) for c in ERROR_CAUSES}
    seconds = sum(s.seconds for s in scores)
    audio = sum(s.audio_seconds for s in scores)
    return {
        "wer": (you + them).wer,
        "wer_you": you.wer,
        "wer_them": them.wer,
        "speaker_accuracy": correct / turns if turns else 1.0,
        "side_accuracy": correct_side / turns if turns else 1.0,
        "word_speaker_accuracy": correct_words / heard if heard else 1.0,
        **_cause_rates(errors, turns),
        "seconds": seconds,
        "realtime_factor": seconds / audio if audio else 0.0,
    }


class AttendeeList(StrEnum):
    """How well the attendee list the pipeline reads matches who is in the meeting."""

    EXACT = "exact"
    ONE_SHORT = "one-short"  # the last one is missing, as when somebody joins late
    ONE_EXTRA = "one-extra"  # somebody on the list never spoke
    NONE = "none"  # nobody filled it in


def listed(attendees: Sequence[str], how: AttendeeList) -> tuple[str, ...]:
    """The attendees as the user would have left them, the person recording first."""
    match how:
        case AttendeeList.EXACT:
            return tuple(attendees)
        case AttendeeList.ONE_SHORT:
            return tuple(attendees[:-1])
        case AttendeeList.ONE_EXTRA:
            return (*attendees, "Somebody Else")
        case AttendeeList.NONE:
            return ()


class FixtureError(RuntimeError):
    """A rendered fixture folder cannot be used."""


def prepare(source: Path, work: Path) -> None:
    """Copies the fixture's inputs to `work`, so the rendered folder is never
    touched and every run starts from the same audio. If the source was
    transcribed in place, its echo canceller kept the unprocessed microphone in
    audio/original/, and that is what gets copied."""
    wavs = sorted((source / "audio").glob("*.wav"))
    if not wavs:
        raise FixtureError(f"{source}: no audio; render it again with `minutes fixtures render`")
    if work.exists():
        shutil.rmtree(work)
    (work / "audio").mkdir(parents=True)
    for name in _INPUTS:
        if (source / name).exists():
            shutil.copy2(source / name, work / name)
    for wav in wavs:
        original = source / "audio" / "original" / wav.name
        shutil.copy2(original if original.exists() else wav, work / "audio" / wav.name)


def run_fixture(
    transcriber: Transcriber,
    source: Path,
    work: Path,
    clock: Callable[[], float] = time.perf_counter,
    attendees: AttendeeList = AttendeeList.EXACT,
) -> FixtureScore:
    """Transcribes a copy of `source` in `work` and scores it. `attendees` says how
    the copy's list differs from who is in the script. Raises
    `FixtureError`, `TranscriptionError`, or `ValueError` for unreadable files."""
    prepare(source, work)
    script = decode_script((work / "script.json").read_text(encoding="utf-8"))
    if any(t.start_ms is None for t in script.turns):
        raise FixtureError(f"{source}: script.json has no turn times; it is not a rendering")
    meta = (work / "meta.json").read_text(encoding="utf-8")
    meeting = decode_meta(meta)
    if not meeting.attendees:
        # Rendered before meta.json had attendees: give the copy the script's, so
        # every rendering is scored the same way without rendering it again.
        meeting = replace(meeting, attendees=attendees_of(script))
    if attendees != AttendeeList.EXACT or meeting != decode_meta(meta):
        meeting = replace(meeting, attendees=listed(meeting.attendees, attendees))
        (work / "meta.json").write_text(encode_meta(meeting), encoding="utf-8")
    started = clock()
    transcriber.transcribe(work, meeting.language)
    seconds = clock() - started
    transcript = work / "transcript.md"
    if not transcript.exists():
        raise FixtureError(f"{work}: the transcriber wrote no transcript.md")
    _, _, turns = decode_transcript(transcript.read_text(encoding="utf-8"))
    if meeting.ended_at is not None:
        audio_seconds = (meeting.ended_at - meeting.started_at).total_seconds()
    else:
        audio_seconds = max(t.end_ms or 0 for t in script.turns) / 1000
    return score(script, turns, seconds, audio_seconds)


def summarize(per_run: Sequence[dict[str, FixtureScore]]) -> dict[str, Summary]:
    """`per_run[i]` maps "<variant>/<case>" to run i's score. Adds the aggregates
    "all" and "<variant>" (every fixture of one variant)."""
    keys = list(per_run[0]) if per_run else []
    variants = sorted({k.split("/")[0] for k in keys})
    out = {k: Summary(tuple(run[k].metrics() for run in per_run)) for k in keys}
    out["all"] = Summary(tuple(aggregate(run.values()) for run in per_run))
    for v in variants:
        out[v] = Summary(
            tuple(aggregate(s for k, s in run.items() if k.startswith(f"{v}/")) for run in per_run)
        )
    return out


def tolerance(metric: str, reference: Summary) -> float:
    """How far a new mean may move from `reference` before it is a change: the
    reference's own run-to-run spread, but never below the metric's floor."""
    spread = reference.spread.get(metric, 0.0)
    if metric in MIN_TOLERANCE:
        return max(spread, MIN_TOLERANCE[metric])
    relative = MIN_TIME_TOLERANCE * abs(reference.mean.get(metric, 0.0))
    return max(spread, relative, MIN_TIME_FLOOR.get(metric, 0.0))


@dataclass(frozen=True, slots=True)
class Change:
    key: str  # fixture or aggregate
    metric: str
    reference: float
    current: float
    tolerance: float

    @property
    def delta(self) -> float:
        return self.current - self.reference

    @property
    def verdict(self) -> str:
        """Whether the change is "better", "worse" or "same" (within tolerance)."""
        if abs(self.delta) <= self.tolerance:
            return "same"
        return "better" if (self.delta > 0) == HIGHER_IS_BETTER[self.metric] else "worse"


def fixtures_of(key: str, results: dict[str, Summary]) -> set[str]:
    """The fixtures behind a key: itself, or every fixture an aggregate adds up."""
    if "/" in key:
        return {key}
    return {k for k in results if "/" in k and (key == "all" or k.startswith(f"{key}/"))}


def compare(current: dict[str, Summary], reference: dict[str, Summary]) -> list[Change]:
    """Every metric of every key the two have in common. An aggregate is only
    compared when both add up the same fixtures: a run of one variant or one
    case would otherwise be measured against the whole dataset."""
    changes = []
    for key, now in current.items():
        if key not in reference:
            continue
        if fixtures_of(key, current) != fixtures_of(key, reference):
            continue
        ref = reference[key]
        for metric in HIGHER_IS_BETTER:
            if metric in now.mean and metric in ref.mean:
                changes.append(
                    Change(key, metric, ref.mean[metric], now.mean[metric], tolerance(metric, ref))
                )
    return changes
