"""Speaker names in the summary eval: does each "Them" label get its person's name?

Who a label really is comes from the script: every transcript line goes to the
script turn sharing the most of its words, and a label belongs to the remote
participant whose words fill most of its lines. This needs no turn times, so it
works on ideal and real transcripts alike.

- name accuracy = labels shown with their person's name / labels with a person;
- name precision = names shown that are right / names shown.

Every inferred name is also kept with its score and whether it was right, so the
threshold (`summary.names.SHOW_NAME`) can be checked against the fixtures.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from minutes.domain.script import MeetingScript
from minutes.domain.speakers import SpeakerName
from minutes.domain.transcript import Turn
from minutes.formats.transcript_md import format_speaker_label
from minutes.summary.names import attendee_named
from minutes.text import normalize


@dataclass(frozen=True, slots=True)
class NamedLabel:
    label: str
    person: str | None  # the participant's name, None when no script turn matches
    name: str | None  # what the pipeline called it, None when unnamed
    score: float | None
    shown: bool
    right: bool  # the name points at the label's person and at nobody else


def names_person(name: str | None, person: str | None, people: Sequence[str]) -> bool:
    """A name is right when it picks out the label's person among all the remote
    people: "Rafael" is right for "Rafael Souza" only if no other Rafael is there."""
    return name is not None and person is not None and attendee_named(name, people) == person


@dataclass(frozen=True, slots=True)
class NameScore:
    labels: int  # remote labels with a person
    shown: int  # names shown
    right: int  # names shown that are the label's person

    @property
    def accuracy(self) -> float | None:
        return self.right / self.labels if self.labels else None

    @property
    def precision(self) -> float | None:
        return self.right / self.shown if self.shown else None

    def __add__(self, other: "NameScore") -> "NameScore":
        return NameScore(
            self.labels + other.labels, self.shown + other.shown, self.right + other.right
        )


def label_people(script: MeetingScript, transcript: Sequence[Turn]) -> dict[str, str]:
    """Each remote label's person: the remote participant whose words fill most of
    its lines."""
    names = {p.id: p.name for p in script.participants}
    said = [(t.speaker, Counter(normalize(t.text).split())) for t in script.turns]
    words: Counter[tuple[str, str]] = Counter()
    for line in transcript:
        if line.speaker.side != "them":
            continue
        heard = Counter(normalize(line.text).split())
        overlap, speaker = max(
            ((sum((heard & bag).values()), who) for who, bag in said), default=(0, "")
        )
        if overlap and speaker != script.you:
            words[format_speaker_label(line.speaker), speaker] += overlap
    best: dict[str, tuple[int, str]] = {}
    for (label, who), n in words.items():
        if n > best.get(label, (0, ""))[0]:
            best[label] = (n, names[who])
    return {label: person for label, (_, person) in best.items()}


def score_names(
    script: MeetingScript, transcript: Sequence[Turn], names: Sequence[SpeakerName]
) -> tuple[NameScore, tuple[NamedLabel, ...]]:
    people = label_people(script, transcript)
    remote = [p.name for p in script.participants if p.id != script.you]
    by_label = {n.label: n for n in names}
    labels = list(dict.fromkeys([*people, *by_label]))
    named: list[NamedLabel] = []
    for label in labels:
        given = by_label.get(label)
        name = given.name if given else None
        named.append(
            NamedLabel(
                label,
                people.get(label),
                name,
                given.score if given else None,
                given is not None and given.shown,
                names_person(name, people.get(label), remote),
            )
        )
    score = NameScore(
        labels=sum(1 for n in named if n.person is not None),
        shown=sum(1 for n in named if n.shown),
        right=sum(1 for n in named if n.shown and n.right),
    )
    return score, tuple(named)
