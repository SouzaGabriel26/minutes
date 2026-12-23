"""Reads the question dataset's library and checks that it is right.

    fixtures/library/library.json       meeting types and questions
    fixtures/library/meetings/<id>/     one folder per meeting, as the app has it

The meetings are read through the same repository as real ones, so whatever indexes
`recordings/` can index them as they are. As with the scripts (`ground_truth.py`), the
schema proves the shape and these checks prove the meaning: a passage that is not in
its meeting, or a count that is off, would make every eval that uses it wrong.
"""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import tzinfo
from pathlib import Path

from minutes.adapters.local_folder import SUMMARY_JSON, LocalFolderRepository
from minutes.domain.library import (
    LISTING,
    UNANSWERED,
    Library,
    MeetingFilter,
    Passage,
    Question,
    QuestionKind,
)
from minutes.domain.meeting import Meeting
from minutes.domain.speakers import SpeakerName
from minutes.domain.summary import StructuredSummary
from minutes.domain.transcript import Note, Turn
from minutes.formats.library_json import decode_library
from minutes.formats.summary_json import decode_summary
from minutes.formats.timestamps import format_hms
from minutes.formats.transcript_md import format_speaker_label
from minutes.ports.repository import MeetingNotFoundError
from minutes.summary.evidence import evidence_problems
from minutes.summary.render import render_markdown
from minutes.text import normalize

LIBRARY = "library.json"
MEETINGS = "meetings"


@dataclass(frozen=True, slots=True)
class MeetingFiles:
    """What one meeting folder holds."""

    meeting: Meeting
    turns: tuple[Turn, ...]
    notes: tuple[Note, ...]
    names: tuple[SpeakerName, ...]
    summary: StructuredSummary | None  # None: transcribed but not summarized
    summary_markdown: str | None

    @property
    def people(self) -> frozenset[str]:
        """Who is known to have taken part: the attendees and the names the app shows."""
        return frozenset(self.meeting.attendees) | {n.name for n in self.names if n.shown}


def load_meeting(root: Path, meeting_id: str) -> MeetingFiles:
    """`root` is the library's meetings folder. Raises ValueError,
    OSError or MeetingNotFoundError."""
    repository = LocalFolderRepository(root)
    stored = repository.load(meeting_id)
    summary = root / meeting_id / SUMMARY_JSON
    return MeetingFiles(
        meeting=stored.meeting,
        turns=stored.transcript or (),
        notes=stored.notes or (),
        names=repository.load_speaker_names(meeting_id),
        summary=decode_summary(summary.read_text(encoding="utf-8")) if summary.exists() else None,
        summary_markdown=None if stored.summary is None else stored.summary.markdown,
    )


def library_problems(folder: Path) -> list[str]:
    """Every problem found in fixtures/library/. Empty means valid."""
    try:
        library = decode_library((folder / LIBRARY).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [f"invalid {LIBRARY}: {e}"]
    root = folder / MEETINGS
    listed = [m.id for m in library.meetings]
    folders = {p.name for p in root.iterdir() if p.is_dir()} if root.is_dir() else set()
    found = [f"meeting {i!r} is listed twice" for i in _duplicates(listed)]
    found += [f"meeting {i!r} has no folder" for i in sorted(set(listed) - folders)]
    found += [f"folder {i!r} is not in {LIBRARY}" for i in sorted(folders - set(listed))]

    files: dict[str, MeetingFiles] = {}
    for meeting_id in sorted(set(listed) & folders):
        try:
            files[meeting_id] = load_meeting(root, meeting_id)
        except (OSError, ValueError, MeetingNotFoundError) as e:
            found.append(f"{meeting_id}: {e}")
            continue
        found += [f"{meeting_id}: {p}" for p in meeting_problems(files[meeting_id])]
    if len(files) < len(set(listed)):
        return found  # the questions' problems would only repeat these
    return found + question_problems(library, files)


def meeting_problems(m: MeetingFiles) -> list[str]:
    found: list[str] = []
    if not m.turns:
        return ["no transcript"]
    starts = [t.start_ms for t in m.turns]
    if starts != sorted(set(starts)):
        found.append("transcript lines are not in order, each at its own time")
    labels = {format_speaker_label(t.speaker) for t in m.turns}
    found += [
        f"speakers.json names {n.label!r}, who never speaks"
        for n in m.names
        if n.label not in labels
    ]
    if m.summary is None:
        if m.summary_markdown is not None:
            found.append(f"summary.md without {SUMMARY_JSON}")
        return found
    if m.summary_markdown != render_markdown(m.summary):
        found.append(f"summary.md is not what {SUMMARY_JSON} renders to")
    if [h.note for h in m.summary.highlights] != [n.text for n in m.notes]:
        found.append("the summary does not have one highlight per note, in order")
    found += [
        f"summary speaker {s.label!r} never speaks"
        for s in m.summary.speakers
        if s.label not in labels
    ]
    return found + evidence_problems(m.summary, m.turns, m.notes)


def question_problems(library: Library, files: Mapping[str, MeetingFiles]) -> list[str]:
    ids = [q.id for q in library.questions]
    found = [f"question {i!r} is used twice" for i in _duplicates(ids)]
    for q in library.questions:
        found += [f"question {q.id}: {p}" for p in _question_problems(q, library, files)]
    return found


def matching(
    where: MeetingFilter, library: Library, files: Mapping[str, MeetingFiles]
) -> frozenset[str]:
    """The ids of the meetings a filter selects."""
    zone = library.asked_at.tzinfo
    return frozenset(m.id for m in library.meetings if _matches(where, m.type, files[m.id], zone))


def _matches(where: MeetingFilter, type: str, m: MeetingFiles, zone: tzinfo | None) -> bool:
    day = m.meeting.started_at.astimezone(zone).date()
    return (
        (where.from_date is None or day >= where.from_date)
        and (where.to_date is None or day <= where.to_date)
        and (where.type is None or type == where.type)
        and (where.person is None or where.person in m.people)
        and (where.summarized is None or (m.summary is not None) == where.summarized)
    )


def _question_problems(
    q: Question, library: Library, files: Mapping[str, MeetingFiles]
) -> list[str]:
    found = [
        f"unknown meeting {i!r}" for i in (q.scope, *q.meetings) if i is not None and i not in files
    ]
    if found:
        return found

    found += [f"meeting {i!r} is listed twice" for i in _duplicates(list(q.meetings))]
    if (q.filter is not None) != (q.kind in LISTING):
        found.append("a filter goes with a count or meeting_type question, and only there")
    elif q.filter is not None:
        expected = matching(q.filter, library, files)
        if set(q.meetings) != expected:
            found.append(f"meetings should be {sorted(expected)}, as its filter selects")
    elif q.kind is QuestionKind.NO_SUMMARY:
        if not q.meetings or any(files[i].summary is not None for i in q.meetings):
            found.append("a no_summary question names meetings that have no summary")
        elif q.scope is not None and q.meetings != (q.scope,):
            found.append("a no_summary question asked in a meeting names that meeting")
    elif q.meetings:
        found.append("only listing and no_summary questions name meetings; use passages")

    if bool(q.facts) == (q.kind in LISTING | UNANSWERED):
        found.append(f"a {q.kind.value} question {'has no' if q.facts else 'needs'} facts")
    for passage in (p for f in q.facts for p in f.passages):
        found += _passage_problems(passage, q.scope, files)
    return found


def _passage_problems(
    p: Passage, scope: str | None, files: Mapping[str, MeetingFiles]
) -> list[str]:
    where = f"{p.source} passage {p.quote!r} at {format_hms(p.at_ms)} of {p.meeting}"
    if p.meeting not in files:
        return [f"{where}: unknown meeting"]
    if scope is not None and p.meeting != scope:
        return [f"{where}: outside the question's meeting"]
    if files[p.meeting].summary is None:
        return [f"{where}: a meeting without a summary is not searchable"]
    quote = normalize(p.quote)
    texts = _texts_at(p, files[p.meeting])
    if not quote or not any(f" {quote} " in f" {normalize(t)} " for t in texts):
        return [f"{where}: not found"]
    return []


def _texts_at(p: Passage, m: MeetingFiles) -> list[str]:
    """What the meeting holds from that source at exactly that time."""
    if p.source == "speech":
        return [t.text for t in m.turns if t.start_ms == p.at_ms]
    if p.source == "note":
        return [n.text for n in m.notes if n.at_ms == p.at_ms]
    if m.summary is None:
        return []
    if p.source == "action_item":
        return [a.task for a in m.summary.action_items if a.evidence.at_ms == p.at_ms]
    return [
        i.text
        for i in (*m.summary.highlights, *m.summary.other_topics)
        if i.evidence is not None and i.evidence.at_ms == p.at_ms
    ]


def _duplicates(ids: list[str]) -> list[str]:
    return [i for i, n in Counter(ids).items() if n > 1]
