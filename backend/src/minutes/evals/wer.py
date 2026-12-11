"""Word error rate: how many words must be substituted, deleted or inserted to
turn what was said into what was transcribed, over the words said.

Words are compared after `normalize` (case, accents, punctuation and spacing
ignored), which works the same for Portuguese and English. Numbers are not
spelled out, so "3" against "three" still counts as a substitution: the fixture
scripts write numbers as words, and a Whisper that switches to digits shows up.
"""

from dataclasses import dataclass

from minutes.fixtures.ground_truth import normalize


@dataclass(frozen=True, slots=True)
class WordErrors:
    reference: int  # words said
    substitutions: int = 0
    deletions: int = 0  # said, not transcribed
    insertions: int = 0  # transcribed, not said (hallucination, leaked echo)

    @property
    def errors(self) -> int:
        return self.substitutions + self.deletions + self.insertions

    @property
    def wer(self) -> float:
        """Errors over words said. Can exceed 1. With nothing said, any
        transcribed word is a full error."""
        if self.reference == 0:
            return float(self.insertions > 0)
        return self.errors / self.reference

    def __add__(self, other: "WordErrors") -> "WordErrors":
        return WordErrors(
            self.reference + other.reference,
            self.substitutions + other.substitutions,
            self.deletions + other.deletions,
            self.insertions + other.insertions,
        )


def words(text: str) -> list[str]:
    return normalize(text).split()


def word_errors(reference: str, hypothesis: str) -> WordErrors:
    """Levenshtein alignment over words, keeping one row at a time. Each cell is
    (errors, substitutions, deletions, insertions); among equal error counts the
    smallest tuple wins, so results are deterministic."""
    ref, hyp = words(reference), words(hypothesis)
    row = [(j, 0, 0, j) for j in range(len(hyp) + 1)]
    for i, r in enumerate(ref, start=1):
        new = [(i, 0, i, 0)]
        for j, h in enumerate(hyp, start=1):
            e, s, d, n = row[j - 1]
            diagonal = (e, s, d, n) if r == h else (e + 1, s + 1, d, n)
            e, s, d, n = row[j]
            up = (e + 1, s, d + 1, n)  # delete r
            e, s, d, n = new[j - 1]
            left = (e + 1, s, d, n + 1)  # insert h
            new.append(min(diagonal, up, left))
        row = new
    _, s, d, n = row[-1]
    return WordErrors(len(ref), s, d, n)
