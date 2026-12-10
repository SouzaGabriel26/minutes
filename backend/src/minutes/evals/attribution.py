"""Speaker attribution: does each line of the script come out under the right
label in transcript.md?

Each ground-truth turn is matched to the transcript line that holds its words:
among the lines that start during the turn (or the line already running when it
starts), the one sharing the most words with it. That line's label is what the
transcript says about who spoke; a turn no line shares a word with was lost, and
counts as wrong.

"You" is always the microphone. The remote voices are numbered by voice
separation in order of appearance, so `Them (Speaker 1)` means nothing until it
is mapped to a participant: each participant gets the label that covers most of
their words, one label per participant (the mapping that agrees with the most
words overall). A participant left without a label has every turn wrong.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import permutations

from minutes.domain.script import MeetingScript, ScriptTurn
from minutes.domain.speaker import Speaker
from minutes.domain.transcript import Turn
from minutes.evals.wer import words

# transcript.md floors start times to whole seconds, and Whisper often starts a
# segment a little before the speech; a line this early still belongs to the turn.
EARLY_MS = 1_000
# Beyond this many remote labels, brute-forcing the mapping gets slow; the
# fixtures have at most four remote participants.
MAX_LABELS = 8


@dataclass(frozen=True, slots=True)
class Attribution:
    turns: int
    correct: int  # right side and, for the remote side, the participant's label
    correct_side: int  # You vs Them only
    mapping: dict[str, Speaker]  # remote participant id -> label

    @property
    def accuracy(self) -> float:
        return self.correct / self.turns if self.turns else 1.0

    @property
    def side_accuracy(self) -> float:
        return self.correct_side / self.turns if self.turns else 1.0


def heard_as(turn: ScriptTurn, transcript: Sequence[Turn]) -> Speaker | None:
    """The label of the transcript line holding `turn`'s words, or None when no
    line around it shares a word with it: a turn that was never transcribed has
    no speaker, so it counts as wrong."""
    assert turn.start_ms is not None and turn.end_ms is not None, "rendered turns only"
    running = [line for line in transcript if line.start_ms <= turn.start_ms]
    starting = [
        line for line in transcript if turn.start_ms - EARLY_MS <= line.start_ms < turn.end_ms
    ]
    # The latest running line per side: in crosstalk both sides can be mid-line.
    latest = {line.speaker.side: line for line in running}
    candidates = [*latest.values(), *starting]
    if not candidates:
        return None
    said = Counter(words(turn.text))

    def shared(line: Turn) -> int:
        return sum((said & Counter(words(line.text))).values())

    # Ties go to the line nearest the turn's start.
    best = max(candidates, key=lambda line: (shared(line), -abs(line.start_ms - turn.start_ms)))
    return best.speaker if shared(best) else None


def attribute(script: MeetingScript, transcript: Sequence[Turn]) -> Attribution:
    heard = [(t, heard_as(t, transcript)) for t in script.turns]
    remote = [p.id for p in script.participants if p.id != script.you]
    mapping = _map_remote(remote, heard, script.you)
    correct = correct_side = 0
    for turn, label in heard:
        if label is None:
            continue
        is_you = turn.speaker == script.you
        if (label.side == "you") == is_you:
            correct_side += 1
            if is_you or mapping.get(turn.speaker) == label:
                correct += 1
    return Attribution(len(script.turns), correct, correct_side, mapping)


def _map_remote(
    remote: list[str], heard: list[tuple[ScriptTurn, Speaker | None]], you: str
) -> dict[str, Speaker]:
    weight: Counter[tuple[str, Speaker]] = Counter()
    for turn, label in heard:
        if turn.speaker != you and label is not None and label.side == "them":
            weight[turn.speaker, label] += len(words(turn.text))
    # Most used labels first, so the cap drops the rarest.
    labels = [label for label, _ in _label_totals(weight).most_common(MAX_LABELS)]
    # Pad with None so there are always enough slots: a participant on None has no label.
    slots: list[Speaker | None] = [*labels, *[None] * len(remote)]
    best: tuple[int, tuple[Speaker | None, ...]] = (-1, ())
    for pick in permutations(slots, len(remote)):
        score = sum(weight[p, label] for p, label in zip(remote, pick, strict=True) if label)
        if score > best[0]:
            best = (score, pick)
    return {p: label for p, label in zip(remote, best[1], strict=True) if label is not None}


def _label_totals(weight: Counter[tuple[str, Speaker]]) -> Counter[Speaker]:
    totals: Counter[Speaker] = Counter()
    for (_, label), n in weight.items():
        totals[label] += n
    return totals
