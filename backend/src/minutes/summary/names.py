"""Names for the transcript's "Them" labels, each with a score; only names scored
at or above SHOW_NAME are shown, the rest stay "Speaker N" for the user to say who
it is.

The score is worked out in code from what can be checked, not taken from the LLM
alone: an LLM's own confidence is a weak signal, so it only sets the starting
point, and an attendee list (when the user typed one) moves it.
"""

from collections.abc import Iterable, Mapping, Sequence

from minutes.domain.speakers import SpeakerName
from minutes.domain.summary import SpeakerIdentity
from minutes.text import normalize

# Chosen so that a name is shown when the LLM is sure (high), or fairly sure
# (medium) of a name that is also on the attendee list; a medium name off the
# list, or any low one, waits for the user. Checked against the fixtures by name
# precision in `minutes eval summary`.
SHOW_NAME = 0.75
CONFIDENCE_SCORE = {"high": 0.8, "medium": 0.6, "low": 0.3}
UNKNOWN_CONFIDENCE = 0.5  # summaries written before the LLM was asked
ON_THE_LIST = 0.15  # the name is one of the attendees
OFF_THE_LIST = -0.3  # attendees are known and the name is none of them


def name_speakers(
    labels: Sequence[str],
    identities: Iterable[SpeakerIdentity],
    attendees: Sequence[str] = (),
    user: Mapping[str, str] | None = None,
) -> tuple[SpeakerName, ...]:
    """A name per remote label of the transcript (`labels`), where one is known.

    `identities` is the summary's `speakers` after its quote check (a name whose
    line was not found is already gone). `attendees` lists the meeting's people,
    the user first. `user` maps labels to the names the user gave, which win."""
    user = dict(user or {})
    remote = list(attendees[1:])
    out: dict[str, SpeakerName] = {}
    for label, name in user.items():
        if label in labels:
            out[label] = SpeakerName(label, name, "user", 1.0, True)
    # One remote attendee and one remote label: no doubt who it is.
    if len(remote) == 1 and len(labels) == 1 and labels[0] not in out:
        out[labels[0]] = SpeakerName(labels[0], remote[0], "attendee", 1.0, True)
    for p in identities:
        if p.label not in labels or p.label in out or not p.name:
            continue
        score = CONFIDENCE_SCORE.get(p.confidence or "", UNKNOWN_CONFIDENCE)
        name = p.name
        if remote:
            match = attendee_named(p.name, remote)
            if match is None:
                score += OFF_THE_LIST
            else:
                score += ON_THE_LIST
                name = match  # "Marcus" said in the call is "Marcus Webb" on the list
        score = round(min(max(score, 0.0), 1.0), 2)
        # A plain "Them" (voice separation did not run) holds every remote person:
        # with several of them, one name would be shown for all.
        several = p.label == "Them" and len(remote) > 1
        out[p.label] = SpeakerName(
            p.label, name, "inferred", score, score >= SHOW_NAME and not several
        )
    return tuple(out[label] for label in labels if label in out)


def attendee_named(name: str, attendees: Sequence[str]) -> str | None:
    """The attendee a name refers to: the same full name, or the same first name
    when exactly one attendee has it. Case and accents do not count."""
    wanted = normalize(name)
    if not wanted:
        return None
    for a in attendees:
        if normalize(a) == wanted:
            return a
    first = wanted.split()[0]
    matches = [a for a in attendees if normalize(a).split()[:1] == [first]]
    return matches[0] if len(matches) == 1 else None
