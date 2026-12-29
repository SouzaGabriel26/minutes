"""The agent's read-only tools: plain functions over the meetings and the search index,
whose results are text for the model.

One `MeetingTools` serves one question. It keeps everything it returned, numbered, which
is what the answer may cite, and it holds the question's scope: in a meeting's chat no
tool reads another meeting, whatever the model asks for.
"""

import unicodedata
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta, tzinfo

from minutes.domain.chat import (
    ListMeetings,
    MeetingState,
    ReadAround,
    ReadSummary,
    SearchPassages,
    Source,
    Step,
    ToolCall,
)
from minutes.domain.chunk import ChunkKind, MeetingChunk
from minutes.domain.meeting import Meeting
from minutes.domain.search import SearchFilter
from minutes.formats.timestamps import format_hms
from minutes.ports.embedder import Embedder
from minutes.ports.repository import MeetingId, MeetingNotFoundError, MeetingRepository
from minutes.ports.search_index import SearchIndex
from minutes.rag.chunking import USER_WORDS, name_matches
from minutes.rag.indexing import summary_hash
from minutes.rag.meeting_type import saved_type
from minutes.rag.search import search
from minutes.text import normalize

SEARCH_LIMIT = 8  # passages per search: about 2,000 tokens when all are speech
MAX_AROUND = 5  # passages before, and after: about 7 minutes of talk each way
MAX_LISTED = 50  # meetings in one list; the count is always of all of them
MAX_UNSEARCHABLE = 5  # named after a search, newest first
TLDR_CHARS = 200

# What the model is told about a meeting it cannot read, with what the user can do.
WHY_NOT = {
    MeetingState.NOT_TRANSCRIBED: "not transcribed yet: the user has to transcribe and "
    "summarize it first",
    MeetingState.NOT_SUMMARIZED: "no summary yet: the user has to summarize it first",
    MeetingState.OUTDATED: "transcribed again after its summary: the user has to summarize "
    "it again",
    MeetingState.NOT_INDEXED: "summarized but not in the search index yet: the index has to be "
    "updated",
    MeetingState.UNREADABLE: "its files cannot be read",
}
KIND_NAMES = {
    ChunkKind.SPEECH: "said in the meeting",
    ChunkKind.NOTE: "note the user typed, said by nobody",
    ChunkKind.SUMMARY: "from the written summary",
    ChunkKind.ACTION_ITEM: "action item from the summary",
}


class _Refused(Exception):
    """A call that cannot run. The message goes to the model, which can ask again."""


class MeetingTools:
    def __init__(
        self,
        repo: MeetingRepository,
        index: SearchIndex,
        embedder: Embedder,
        scope: MeetingId | None = None,
        zone: tzinfo | None = None,  # the user's; None: this computer's
    ) -> None:
        """Raises `MeetingNotFoundError` for a scope that is not a meeting."""
        self._repo = repo
        self._index = index
        self._embedder = embedder
        self._scope = scope
        self._zone = zone
        entries = repo.list_meetings()
        if scope is not None:
            entries = [e for e in entries if e.id == scope]
            if not entries:
                raise MeetingNotFoundError(scope)
        self._meetings: dict[MeetingId, Meeting] = {
            e.id: e.meeting for e in entries if e.meeting is not None
        }
        self._ids = {unicodedata.normalize("NFC", m): m for m in self._meetings}
        self._broken = len(entries) - len(self._meetings)
        self._indexed = index.meetings()
        self._states: dict[MeetingId, MeetingState] = {}
        self._people: dict[MeetingId, tuple[str, ...]] = {}
        self._sources: list[Source] = []
        self._numbers: dict[tuple[MeetingId, int | None], int] = {}  # by place in the meeting
        self._places: dict[int, int | None] = {}

    @property
    def sources(self) -> dict[int, Source]:
        """Everything returned so far, by number."""
        return {s.number: s for s in self._sources}

    def run(self, call: ToolCall) -> str:
        """Raises `EmbedderError` and the index's own errors; a call that makes no sense
        is answered with what is wrong with it."""
        call = self._with_folder_name(call)
        try:
            match call:
                case ListMeetings():
                    return self._list(call)
                case SearchPassages():
                    return self._search(call)
                case ReadAround():
                    return self._read_around(call)
                case ReadSummary():
                    return self._read_summary(call)
        except _Refused as e:
            return str(e)

    def step(self, call: ToolCall) -> Step:
        """What the user sees while the call runs."""
        call = self._with_folder_name(call)
        match call:
            case ListMeetings():
                return Step("list_meetings", "Looking through your meetings")
            case SearchPassages():
                where = f" in {self._title(call.meeting_id)}" if call.meeting_id else ""
                return Step("search_passages", f"Searching for “{call.text.strip()}”{where}")
            case ReadAround():
                source = self.sources.get(call.source)
                where = f" in {source.title}" if source else ""
                return Step("read_around", f"Reading that part of the conversation{where}")
            case ReadSummary():
                title = self._title(call.meeting_id)
                return Step("read_summary", f"Reading the summary of {title}")

    def state(self, meeting_id: MeetingId) -> MeetingState:
        if meeting_id not in self._states:
            self._states[meeting_id] = self._find_state(meeting_id)
        return self._states[meeting_id]

    # --- the tools ---

    def _list(self, call: ListMeetings) -> str:
        found = self._matching(call.since, call.until, call.person)
        if call.summarized is not None:
            found = [m for m in found if self._summarized(m) == call.summarized]
        count = "1 meeting" if len(found) == 1 else f"{len(found)} meetings"
        lines = [f"{count} in total."]
        lines += [self._meeting_line(m) for m in found[:MAX_LISTED]]
        if len(found) > MAX_LISTED:
            lines.append(
                f"Only the newest {MAX_LISTED} are listed. Ask for a shorter period for the others."
            )
        if self._broken:
            lines.append(f"Not counted: {self._broken} with a file that cannot be read.")
        return "\n".join(lines)

    def _search(self, call: SearchPassages) -> str:
        if not call.text.strip():
            raise _Refused("The search text is empty.")
        if call.meeting_id is not None:
            self._check(call.meeting_id)
        found = self._matching(call.since, call.until, None, call.meeting_id)
        searchable = [m for m in found if self.state(m) is MeetingState.SEARCHABLE]
        # The meetings are chosen here, scope and period included, so the index never
        # brings one that is out of scope or that was deleted since it was made.
        where = SearchFilter(
            meetings=frozenset(searchable), kinds=call.kinds or None, person=call.person
        )
        hits = (
            search(self._index, self._embedder, call.text, where, limit=SEARCH_LIMIT)
            if searchable
            else []
        )
        lines = [self._passage(h.chunk, h.position) for h in hits] or ["Nothing found."]
        hidden = [m for m in found if m not in set(searchable)]
        if call.person is not None:
            hidden = [m for m in hidden if self._was_in(m, call.person)]
        if hidden:
            lines.append(f"Not searched, {len(hidden)} that cannot be read yet:")
            lines += [self._meeting_line(m) for m in hidden[:MAX_UNSEARCHABLE]]
            if len(hidden) > MAX_UNSEARCHABLE:
                lines.append("(only the newest are named)")
        return "\n".join(lines)

    def _read_around(self, call: ReadAround) -> str:
        source = self.sources.get(call.source)
        if source is None:
            raise _Refused(f"There is no [{call.source}] in the results so far.")
        self._check_readable(source.meeting_id)
        chunks = self._index.read(source.meeting_id)
        speech = [i for i, c in enumerate(chunks) if c.kind is ChunkKind.SPEECH]
        if not speech:
            raise _Refused("That meeting has no speech.")
        place = self._places[source.number]
        if place in speech:
            at = speech.index(place)
        else:
            # A note, a summary item or a whole meeting: what was being said at its time,
            # or the start when it has none.
            begun = [
                n
                for n, i in enumerate(speech)
                if source.start_ms is not None and (chunks[i].start_ms or 0) <= source.start_ms
            ]
            at = begun[-1] if begun else 0
        before, after = (min(max(n, 0), MAX_AROUND) for n in (call.before, call.after))
        first, last = max(0, at - before), at + after
        lines = [self._passage(chunks[i], i) for i in speech[first : last + 1]]
        if first == 0:
            lines.insert(0, "(the meeting starts here)")
        if last >= len(speech) - 1:
            lines.append("(the meeting ends here)")
        return "\n".join(lines)

    def _read_summary(self, call: ReadSummary) -> str:
        self._check(call.meeting_id)
        self._check_readable(call.meeting_id)
        written = [
            self._passage(c, i)
            for i, c in enumerate(self._index.read(call.meeting_id))
            if c.kind in (ChunkKind.SUMMARY, ChunkKind.ACTION_ITEM)
        ]
        if written:
            return "\n".join([self._meeting_line(call.meeting_id), *written])
        # A summary from before it was structured is only Markdown, with no moments to cite.
        summary = self._repo.load(call.meeting_id).summary
        if summary is None:
            raise _Refused("That meeting's summary is gone.")
        return f"{self._meeting_line(call.meeting_id)}\n{summary.markdown.strip()}"

    # --- which meetings ---

    def _with_folder_name(self, call: ToolCall) -> ToolCall:
        """An id is a folder's name, whose accents macOS may keep as separate characters.
        A model writes them as one, which is another string."""
        if not isinstance(call, SearchPassages | ReadSummary) or call.meeting_id is None:
            return call
        composed = unicodedata.normalize("NFC", call.meeting_id)
        return replace(call, meeting_id=self._ids.get(composed, call.meeting_id))

    def _check(self, meeting_id: MeetingId) -> None:
        if meeting_id in self._meetings:
            return
        if self._scope is not None:
            raise _Refused(f"This chat can only read the meeting {self._scope}.")
        raise _Refused(f"There is no meeting with the id {meeting_id!r}. Use an id from a result.")

    def _check_readable(self, meeting_id: MeetingId) -> None:
        if self.state(meeting_id) is not MeetingState.SEARCHABLE:
            raise _Refused(f"It cannot be read:\n{self._meeting_line(meeting_id)}")

    def _matching(
        self,
        since: date | None,
        until: date | None,
        person: str | None,
        meeting_id: MeetingId | None = None,
    ) -> list[MeetingId]:
        """Newest first."""
        found = []
        for m, meeting in self._meetings.items():
            day = meeting.started_at.astimezone(self._zone).date()
            if (
                (meeting_id is None or m == meeting_id)
                and (since is None or day >= since)
                and (until is None or day <= until)
                and (person is None or self._was_in(m, person))
            ):
                found.append(m)
        return found

    def _was_in(self, meeting_id: MeetingId, person: str) -> bool:
        return normalize(person) in USER_WORDS or any(
            name_matches(person, name) or name_matches(name, person)
            for name in self._people_in(meeting_id)
        )

    def _people_in(self, meeting_id: MeetingId) -> tuple[str, ...]:
        """The attendees, then the names the app shows for voices that are nobody's."""
        if meeting_id not in self._people:
            attendees = self._meetings[meeting_id].attendees
            try:
                named = [n.name for n in self._repo.load_speaker_names(meeting_id) if n.shown]
            except (ValueError, OSError, MeetingNotFoundError):
                named = []
            known = {normalize(name) for name in attendees}
            others = [name for name in named if normalize(name) not in known]
            self._people[meeting_id] = (*attendees, *dict.fromkeys(others))
        return self._people[meeting_id]

    def _summarized(self, meeting_id: MeetingId) -> bool:
        return self.state(meeting_id) not in (
            MeetingState.NOT_TRANSCRIBED,
            MeetingState.NOT_SUMMARIZED,
            MeetingState.UNREADABLE,
        )

    def _find_state(self, meeting_id: MeetingId) -> MeetingState:
        if meeting_id not in self._meetings:
            return MeetingState.UNREADABLE  # its meta.json; the index may still know it
        known = self._indexed.get(meeting_id)
        if known is not None and known.chunks is not None:
            return MeetingState.SEARCHABLE
        try:
            stored = self._repo.load(meeting_id)
        except (ValueError, OSError, MeetingNotFoundError):
            return MeetingState.UNREADABLE
        if not stored.transcript:
            return MeetingState.NOT_TRANSCRIBED
        if stored.summary is None:
            return MeetingState.NOT_SUMMARIZED
        if known is None or known.summary != summary_hash(stored.summary.markdown):
            return MeetingState.NOT_INDEXED  # summarized since the index was made
        return MeetingState.OUTDATED

    # --- what the model reads ---

    def _title(self, meeting_id: MeetingId) -> str:
        meeting = self._meetings.get(meeting_id)
        return meeting.title if meeting else "a meeting"

    def _when(self, moment: datetime) -> str:
        return f"{moment.astimezone(self._zone):%a %Y-%m-%d %H:%M}"

    def _number(
        self, meeting_id: MeetingId, place: int | None, make: Callable[[int], Source]
    ) -> tuple[int, bool]:
        """The source's number and whether it is new. The same passage keeps its number."""
        key = (meeting_id, place)
        if key in self._numbers:
            return self._numbers[key], False
        number = len(self._sources) + 1
        self._numbers[key], self._places[number] = number, place
        self._sources.append(make(number))
        return number, True

    def _meeting_line(self, meeting_id: MeetingId) -> str:
        meeting, state = self._meetings[meeting_id], self.state(meeting_id)
        about = "" if state is not MeetingState.SEARCHABLE else self._tldr(meeting_id)
        number, new = self._number(
            meeting_id,
            None,
            lambda n: Source(n, meeting_id, meeting.title, meeting.started_at, state, about),
        )
        parts = [f"[{number}] meeting “{meeting.title}”", self._when(meeting.started_at)]
        if not new:
            return " · ".join([*parts, f"id: {meeting_id}"])
        kind = saved_type(self._repo, meeting_id)
        if kind is not None:
            parts.append(f"type: {kind.name}")
        if meeting.ended_at is not None:
            parts.append(
                f"{round((meeting.ended_at - meeting.started_at) / timedelta(minutes=1))} min"
            )
        people = self._people_in(meeting_id)
        if meeting.attendees:
            people = (f"{people[0]} (the user)", *people[1:])
        if people:
            parts.append(f"with {', '.join(people)}")
        parts.append(f"id: {meeting_id}")
        if state is not MeetingState.SEARCHABLE:
            parts.append(f"CANNOT BE READ, {WHY_NOT[state]}")
        elif about:
            parts.append(about)
        return " · ".join(parts)

    def _tldr(self, meeting_id: MeetingId) -> str:
        try:
            summary = self._repo.load_structured_summary(meeting_id)
        except (ValueError, OSError, MeetingNotFoundError):
            return ""
        text = "" if summary is None else " ".join(summary.tldr.split())
        return text if len(text) <= TLDR_CHARS else f"{text[:TLDR_CHARS].rstrip()}…"

    def _passage(self, chunk: MeetingChunk, place: int) -> str:
        number, new = self._number(
            chunk.meeting_id,
            place,
            lambda n: Source(
                n,
                chunk.meeting_id,
                chunk.title,
                chunk.started_at,
                MeetingState.SEARCHABLE,
                chunk.text,
                chunk.kind,
                chunk.start_ms,
                chunk.end_ms,
            ),
        )
        if not new:
            return f"[{number}] (already shown)"
        parts = [f"[{number}] {KIND_NAMES[chunk.kind]}", f"“{chunk.title}”"]
        parts.append(self._when(chunk.started_at))
        if chunk.start_ms is not None:
            parts.append(f"at {format_hms(chunk.start_ms)}")
        parts.append(f"id: {chunk.meeting_id}")
        return f"{' · '.join(parts)}\n{chunk.text}"
