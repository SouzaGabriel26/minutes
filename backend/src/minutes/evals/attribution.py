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

Each wrong turn also gets one cause, checked in this order, so the next change
knows what to attack:

- `missing_turn`: no transcript line holds its words;
- `wrong_side`: it came out on the other side (You vs Them), mostly echo;
- `shared_line`: its line also holds the words of another person's turn, so one
  label cannot be right for both (Whisper joined them, or they talked over each other);
- `split_voice`: its label is one no participant was mapped to, an extra label
  voice separation made by splitting a voice;
- `merged_voices`: its label belongs to another participant, whose voice
  separation put both people under one label.

Turns are matched to whole lines, so cutting the transcript into shorter lines can
move that number without anyone's words changing hands. `word_accuracy` does not
depend on where lines break: of the remote words the transcript got right, the
share under the label of the person who said them.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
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


# The causes of a wrong turn, in the order they are checked.
ERROR_CAUSES = ("missing_turn", "wrong_side", "shared_line", "split_voice", "merged_voices")


@dataclass(frozen=True, slots=True)
class Attribution:
    turns: int
    correct: int  # right side and, for the remote side, the participant's label
    correct_side: int  # You vs Them only
    mapping: dict[str, Speaker]  # remote participant id -> label
    errors: dict[str, int] = field(default_factory=dict)  # cause -> wrong turns
    words: int = 0  # remote words the transcript holds
    correct_words: int = 0  # of those, under their speaker's label

    @property
    def accuracy(self) -> float:
        return self.correct / self.turns if self.turns else 1.0

    @property
    def side_accuracy(self) -> float:
        return self.correct_side / self.turns if self.turns else 1.0

    @property
    def word_accuracy(self) -> float:
        return self.correct_words / self.words if self.words else 1.0


def heard_as(turn: ScriptTurn, transcript: Sequence[Turn]) -> Speaker | None:
    """The label of the transcript line holding `turn`'s words, or None when no
    line around it shares a word with it: a turn that was never transcribed has
    no speaker, so it counts as wrong."""
    line = heard_in(turn, transcript)
    return None if line is None else transcript[line].speaker


def heard_in(turn: ScriptTurn, transcript: Sequence[Turn]) -> int | None:
    """The index of the transcript line holding `turn`'s words, or None."""
    assert turn.start_ms is not None and turn.end_ms is not None, "rendered turns only"
    running = [i for i, line in enumerate(transcript) if line.start_ms <= turn.start_ms]
    starting = [
        i
        for i, line in enumerate(transcript)
        if turn.start_ms - EARLY_MS <= line.start_ms < turn.end_ms
    ]
    # The latest running line per side: in crosstalk both sides can be mid-line.
    latest = {transcript[i].speaker.side: i for i in running}
    candidates = [*latest.values(), *starting]
    if not candidates:
        return None
    said = Counter(words(turn.text))

    def shared(i: int) -> int:
        return sum((said & Counter(words(transcript[i].text))).values())

    # Ties go to the line nearest the turn's start.
    best = max(candidates, key=lambda i: (shared(i), -abs(transcript[i].start_ms - turn.start_ms)))
    return best if shared(best) else None


def attribute(script: MeetingScript, transcript: Sequence[Turn]) -> Attribution:
    lines = [heard_in(t, transcript) for t in script.turns]
    heard = [
        (t, None if i is None else transcript[i].speaker)
        for t, i in zip(script.turns, lines, strict=True)
    ]
    remote = [p.id for p in script.participants if p.id != script.you]
    mapping = _map_remote(remote, heard, script.you)
    # Who said the words each line holds.
    speakers_of: dict[int, set[str]] = {}
    for turn, i in zip(script.turns, lines, strict=True):
        if i is not None:
            speakers_of.setdefault(i, set()).add(turn.speaker)
    owners = {label: p for p, label in mapping.items()}
    correct = correct_side = 0
    errors = dict.fromkeys(ERROR_CAUSES, 0)
    for (turn, label), i in zip(heard, lines, strict=True):
        if label is None or i is None:
            errors["missing_turn"] += 1
            continue
        is_you = turn.speaker == script.you
        if (label.side == "you") != is_you:
            errors["wrong_side"] += 1
            continue
        correct_side += 1
        if is_you or mapping.get(turn.speaker) == label:
            correct += 1
        elif len(speakers_of[i]) > 1:
            errors["shared_line"] += 1
        elif label not in owners:
            errors["split_voice"] += 1
        else:
            errors["merged_voices"] += 1
    matched, correct_words = _words_by_speaker(script, transcript, mapping)
    return Attribution(
        len(script.turns), correct, correct_side, mapping, errors, matched, correct_words
    )


def _words_by_speaker(
    script: MeetingScript, transcript: Sequence[Turn], mapping: dict[str, Speaker]
) -> tuple[int, int]:
    """The remote words found in the transcript, in order, and how many of them are
    under their speaker's label. Words lost or misheard are the WER's to count."""
    said = [
        (w, mapping.get(t.speaker))
        for t in script.turns
        if t.speaker != script.you
        for w in words(t.text)
    ]
    heard = [
        (w, line.speaker)
        for line in transcript
        if line.speaker.side == "them"
        for w in words(line.text)
    ]
    pairs = [
        (said[block.a + i][1], heard[block.b + i][1])
        for block in SequenceMatcher(
            None, [w for w, _ in said], [w for w, _ in heard], autojunk=False
        ).get_matching_blocks()
        for i in range(block.size)
    ]
    return len(pairs), sum(who == label for who, label in pairs)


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
