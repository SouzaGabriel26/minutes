"""A meeting split into the chunks that get embedded and searched.

Speech is joined turn by turn up to a size, since one turn ("Sure, Friday.") says
too little to be found by itself. Each note, summary topic and action item is a
chunk of its own, whatever its size: they are short, and joining them would blur
what was said, what the user typed and what the LLM wrote.
"""

import hashlib
import re
from collections.abc import Iterable, Sequence
from datetime import timedelta

from minutes.domain.chunk import ChunkKind, ChunkSpeaker, MeetingChunk
from minutes.domain.meeting import Meeting
from minutes.domain.speaker import Speaker
from minutes.domain.speakers import SpeakerName
from minutes.domain.summary import ActionItem, Evidence, SpeakerIdentity, StructuredSummary
from minutes.domain.transcript import Note, Turn
from minutes.formats.transcript_md import format_speaker_label
from minutes.text import normalize

# How much speech goes in one chunk: about a minute and a half of talk. In `minutes eval
# retrieval`, 150 finds less, and 450 and 600 find the same but point at a longer stretch.
MAX_CHUNK_TOKENS = 300
# Tokens are estimated from characters, so chunking needs no model and a new
# embedding model does not move the chunks. 4 is the usual figure for English;
# Portuguese runs slightly more tokens for the same text.
CHARS_PER_TOKEN = 4
# Hex digits of a chunk's key: only the chunks of one meeting have to differ.
KEY_LENGTH = 16

YOU = format_speaker_label(Speaker.you())
# How the summary (asked for "Me"), old transcripts and an unset name in the app's
# settings write the user.
USER_WORDS = {"me", "you"}


def chunk_meeting(
    meeting_id: str,
    meeting: Meeting,
    turns: Sequence[Turn],
    notes: Iterable[Note] = (),
    summary: StructuredSummary | None = None,
    names: Iterable[SpeakerName] = (),
    max_tokens: int = MAX_CHUNK_TOKENS,
) -> tuple[MeetingChunk, ...]:
    """Every turn, note and summary item of the meeting, in that order.

    `names` is speakers.json; speech names the user from the attendees and the others only
    as the app shows them. An action item keeps the owner the summary wrote when
    nothing better is known."""
    keyed = keyed_chunks(meeting_id, meeting, turns, notes, summary, names, max_tokens)
    return tuple(chunk for _, chunk in keyed)


def keyed_chunks(
    meeting_id: str,
    meeting: Meeting,
    turns: Sequence[Turn],
    notes: Iterable[Note] = (),
    summary: StructuredSummary | None = None,
    names: Iterable[SpeakerName] = (),
    max_tokens: int = MAX_CHUNK_TOKENS,
) -> tuple[tuple[str, MeetingChunk], ...]:
    """`chunk_meeting`'s chunks, each with a key: its kind, time and words before any name
    is laid over them. Naming a voice keeps the key, and so the context written for it; an
    edited note, another transcript or a new summary makes another one."""
    if max_tokens < 1:
        raise ValueError(f"max_tokens must be at least 1, not {max_tokens}")
    people = _People(meeting, names, () if summary is None else summary.speakers)

    def chunk(
        kind: ChunkKind,
        text: str,
        span: tuple[int, int] | None,
        speakers: tuple[ChunkSpeaker, ...] = (),
        unnamed: str | None = None,
    ) -> tuple[str, MeetingChunk]:
        start_ms, end_ms = span or (None, None)
        written = f"{kind} {start_ms} {text if unnamed is None else unnamed}"
        key = hashlib.sha256(written.encode()).hexdigest()[:KEY_LENGTH]
        return key, MeetingChunk(
            kind=kind,
            text=text,
            meeting_id=meeting_id,
            title=meeting.title,
            started_at=meeting.started_at,
            speakers=speakers,
            start_ms=start_ms,
            end_ms=end_ms,
        )

    chunks = [
        chunk(ChunkKind.SPEECH, text, span, speakers, unnamed)
        for text, unnamed, span, speakers in _speech(
            turns, meeting, people, max_tokens * CHARS_PER_TOKEN
        )
    ]
    chunks += [
        chunk(ChunkKind.NOTE, n.text.strip(), (n.at_ms, n.at_ms)) for n in notes if n.text.strip()
    ]
    if summary is None:
        return tuple(chunks)

    written: list[tuple[str, Evidence | None]] = [(summary.tldr, None)]
    written += [(f"{h.heading.strip()}\n{h.text.strip()}", h.evidence) for h in summary.highlights]
    written += [(t.text, t.evidence) for t in summary.other_topics]
    for text, evidence in written:
        if text.strip():  # summary.json allows a text of only spaces
            at = None if evidence is None else (evidence.at_ms, evidence.at_ms)
            chunks.append(chunk(ChunkKind.SUMMARY, text.strip(), at))
    for a in summary.action_items:
        if not a.task.strip():
            continue
        owner = people.owner(a.owner) if a.owner.strip() else None
        at = (a.evidence.at_ms, a.evidence.at_ms)
        chunks.append(
            chunk(
                ChunkKind.ACTION_ITEM,
                _action_text(a, owner),
                at,
                (owner,) if owner else (),
                f"{a.owner}: {a.task}",
            )
        )
    return tuple(chunks)


def searched_text(chunk: MeetingChunk) -> str:
    """What is embedded and matched by words: the context, then the chunk itself."""
    return f"{chunk.context}\n{chunk.text}" if chunk.context else chunk.text


class _People:
    """Who the labels of one meeting are."""

    def __init__(
        self,
        meeting: Meeting,
        names: Iterable[SpeakerName],
        identities: Iterable[SpeakerIdentity],
    ) -> None:
        names = tuple(names)
        self._names = {n.label: n.name for n in names if n.shown}
        # attendees[0] is the person recording, "Me" when the app has no name for them.
        for user in meeting.attendees[:1]:
            if user.strip() and normalize(user) not in USER_WORDS:
                self._names[YOU] = user
        # Everyone an owner's name can mean, with the label when it is sure. The same
        # name twice stays twice: two people named Ana are two people.
        self._everyone: list[tuple[str | None, str]] = list(self._names.items())
        others = [
            name
            for name in meeting.attendees
            if normalize(name) and normalize(name) not in USER_WORDS
        ]
        for name in self._names.values():
            same = [other for other in others if normalize(other) == normalize(name)]
            if same:
                others.remove(same[0])  # already there, with a label
        self._everyone += [(None, name) for name in others]
        self._everyone += [(None, n.name) for n in names if not n.shown]
        # Whom the summary meant by a name, before the user corrected any.
        self._identities = [(p.label, p.name) for p in identities if p.name]

    def labelled(self, label: str) -> ChunkSpeaker:
        return ChunkSpeaker(label, self._names.get(label))

    def owner(self, owner: str) -> ChunkSpeaker:
        """An action item's owner: "Me", a transcript label, or a name. A name is
        matched back to its label only when there is no doubt who it is; otherwise it
        stays as the summary wrote it, since a task given to the wrong person is worse
        than one with no label."""
        owner = " ".join(owner.split())
        if normalize(owner) in USER_WORDS:
            return self.labelled(YOU)
        if re.fullmatch(r"Them(?: \(Speaker [0-9]+\))?", owner):
            return self.labelled(owner)
        people = [(label, name) for label, name in self._everyone if name_matches(owner, name)]
        meant = [label for label, name in self._identities if name_matches(owner, name)]
        if any(k in self._names and not name_matches(owner, self._names[k]) for k in meant):
            # The user renamed the voice the summary gave this name to, so the task goes
            # with the voice, unless the name is also somebody else's.
            if len(meant) == 1 and not people:
                return self.labelled(meant[0])
        elif len(people) == 1:
            return ChunkSpeaker(*people[0])
        # Nobody, several people, or one whose voice was split in two: a label would be a guess.
        return ChunkSpeaker(None, owner)


def name_matches(written: str, name: str) -> bool:
    """Whether a name the summary wrote can be this person's. A first name alone can
    stand for a full one, but "Ana Lima" is not "Ana Souza" and "Ana and Bo" is not
    Ana, so several words must match in full."""
    wanted, known = normalize(written), normalize(name)
    return bool(wanted) and (known == wanted or known.split()[:1] == [wanted])


def _shown(speaker: ChunkSpeaker) -> str:
    return speaker.name or speaker.label or ""


def _action_text(item: ActionItem, owner: ChunkSpeaker | None) -> str:
    due = f" ({item.due.strip()})" if item.due and item.due.strip() else ""
    task = f"{item.task.strip()}{due}"
    return f"{_shown(owner)}: {task}" if owner else task


def _speech(
    turns: Sequence[Turn], meeting: Meeting, people: _People, max_chars: int
) -> Iterable[tuple[str, str, tuple[int, int], tuple[ChunkSpeaker, ...]]]:
    """(text, the same with labels for names, span, speakers) per speech chunk. A turn
    longer than `max_chars` is split into chunks of its own, and is the only turn ever cut.

    Sizes count the label and not the name, so naming a voice never moves a boundary."""
    lines: list[str] = []
    unnamed: list[str] = []
    speakers: list[ChunkSpeaker] = []
    start = end = 0

    for i, turn in enumerate(turns):
        if not turn.text.strip():
            continue
        speaker = people.labelled(format_speaker_label(turn.speaker))
        name, label = f"{_shown(speaker)}: ", f"{speaker.label}: "
        line = label + turn.text.strip()
        turn_end = _turn_end(turns, i, meeting)

        if lines and len("\n".join([*unnamed, line])) > max_chars:
            yield "\n".join(lines), "\n".join(unnamed), (start, end), _once(speakers)
            lines, unnamed, speakers = [], [], []
        if len(line) > max_chars:
            # The transcript has no time inside a turn, so every piece has the turn's.
            for piece in _split(turn.text.strip(), max(1, max_chars - len(label))):
                yield name + piece, label + piece, (turn.start_ms, turn_end), (speaker,)
            continue
        if not lines:
            start, end = turn.start_ms, turn_end
        start = min(start, turn.start_ms)  # a hand-edited transcript may be out of order
        lines.append(name + turn.text.strip())
        unnamed.append(line)
        speakers.append(speaker)
        end = max(end, turn_end)

    if lines:
        yield "\n".join(lines), "\n".join(unnamed), (start, end), _once(speakers)


def _once(speakers: Iterable[ChunkSpeaker]) -> tuple[ChunkSpeaker, ...]:
    return tuple(dict.fromkeys(speakers))


def _turn_end(turns: Sequence[Turn], i: int, meeting: Meeting) -> int:
    """transcript.md has no end times: a turn lasts until the next one starts, and the
    last one until the meeting ends, when that is known."""
    start = turns[i].start_ms
    if i + 1 < len(turns):
        return max(start, turns[i + 1].start_ms)
    if meeting.ended_at is None:
        return start
    return max(start, (meeting.ended_at - meeting.started_at) // timedelta(milliseconds=1))


def _split(text: str, max_chars: int) -> list[str]:
    """Pieces of at most `max_chars`, cut after a sentence where one ends in the
    second half (an earlier cut would leave a piece too short to be found), else
    between words, else (one endless word) anywhere."""
    pieces: list[str] = []
    while len(text) > max_chars:
        # One more character than fits, so a break right at the limit is seen.
        window = text[: max_chars + 1]
        sentences = [m.start() for m in re.finditer(r"(?<=[.!?…])\s", window)]
        breaks = [i for i in sentences if i >= max_chars // 2] or [
            m.start() for m in re.finditer(r"\s", window)
        ]
        cut = breaks[-1] if breaks else max_chars
        pieces.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return [*pieces, text] if text else pieces
