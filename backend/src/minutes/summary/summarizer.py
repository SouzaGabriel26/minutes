"""Writes a meeting's summary with one structured LLM call (Phase 2, step A).

The prompt is `scripts/summary-prompt.md`, sent as the system prompt; the meeting
(notes, then transcript) is the user message, as `scripts/summarize.sh` sent it.
The answer is JSON that follows `summary_json_schema()`: every item carries a quote
of the transcript, which code checks (`evidence.py`). Quotes that fail are sent
back once; items still unsupported after that are dropped and logged. summary.md
is rendered from what is left.
"""

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence

from minutes.domain.summary import StructuredSummary, Summary
from minutes.domain.transcript import Note, Turn
from minutes.formats.notes_md import decode_notes, encode_notes
from minutes.formats.summary_json import decode_draft, summary_json_schema
from minutes.formats.transcript_md import (
    decode_transcript,
    encode_transcript,
    format_speaker_label,
)
from minutes.ports.llm import LLMError, LLMProvider, LLMRequest
from minutes.ports.repository import MeetingId, MeetingRepository
from minutes.ports.summarizer import Summarizer, SummaryError
from minutes.summary.evidence import cited, drop_unsupported, evidence_problems
from minutes.summary.names import name_speakers
from minutes.summary.render import render_markdown

log = logging.getLogger(__name__)

NO_TRANSCRIPT = "No transcript.md yet — transcribe first"
# The first answer and one correction. A second correction rarely fixes what the
# first did not, and each call costs as much as the summary.
MAX_ATTEMPTS = 2


def summary_input(
    transcript_md: str,
    notes_md: str | None,
    attendees: Sequence[str] = (),
    named: Mapping[str, str] | None = None,
) -> str:
    """What summarize.sh piped into `claude -p`: notes.md, a newline, transcript.md;
    preceded, when known, by who took part and the labels the user already named."""
    context = []
    if attendees:
        context.append(f"Attendees: {', '.join(attendees)}")
    if named:
        context.append("Named by me: " + "; ".join(f"{k} = {v}" for k, v in named.items()))
    head = f"# Meeting context\n\n{chr(10).join(context)}\n\n" if context else ""
    return f"{head}{notes_md or ''}\n{transcript_md}"


def correction_input(meeting: str, answer: str, problems: list[str]) -> str:
    """The meeting again, the rejected answer, and what to fix in it."""
    listed = "\n".join(f"- {p}" for p in problems)
    return (
        f"{meeting}\n\n---\n\nYour previous answer:\n{answer}\n\n"
        f"It was rejected for these reasons:\n{listed}\n\n"
        "Answer again with the whole summary. Copy each quote word for word from one "
        "transcript line and give that line's timestamp; drop an item you cannot quote."
    )


class LLMSummarizer:
    """Implements `minutes.ports.summarizer.Summarizer` over any `LLMProvider`."""

    def __init__(self, llm: LLMProvider, prompt: str, max_attempts: int = MAX_ATTEMPTS) -> None:
        self._llm = llm
        self._prompt = prompt
        self._max_attempts = max_attempts

    def summarize(
        self,
        transcript_md: str,
        notes_md: str | None,
        attendees: Sequence[str] = (),
        named: Mapping[str, str] | None = None,
    ) -> Summary:
        try:
            _, _, turns = decode_transcript(transcript_md)
        except ValueError as e:
            raise SummaryError(f"cannot read the transcript: {e}") from e
        notes = _notes(notes_md)
        meeting = summary_input(transcript_md, notes_md, attendees, named)
        schema = summary_json_schema()
        prompt = meeting
        best: StructuredSummary | None = None
        best_problems = 0
        model: str | None = None
        for attempt in range(1, self._max_attempts + 1):
            request = LLMRequest(
                prompt=prompt,
                system=self._prompt,
                json_schema=schema,
                purpose="summary" if attempt == 1 else "summary-correction",
            )
            try:
                response = self._llm.complete(request)
            except LLMError as e:
                if best is not None:
                    break  # keep the first answer, minus what fails the check
                raise SummaryError(str(e)) from e
            answer = response.text
            model = model or response.model
            try:
                draft = decode_draft(answer)
            except ValueError as e:
                problems = [f"the answer does not follow the JSON Schema: {e}"]
            else:
                problems = evidence_problems(draft, turns, notes)
                _log_quotes(draft, problems, attempt)
                # A correction that made things worse does not replace the first answer.
                if best is None or len(problems) <= best_problems:
                    best, best_problems = draft, len(problems)
                if not problems:
                    break
            prompt = correction_input(meeting, answer, problems)
        if best is None:
            raise SummaryError(f"no valid summary after {self._max_attempts} attempts")
        return _finish(best, turns, notes, model)


def _notes(notes_md: str | None) -> list[Note]:
    """The notes a speaker's name may be quoted from. Unreadable notes only cost that."""
    if not notes_md:
        return []
    try:
        return decode_notes(notes_md)[1]
    except ValueError as e:
        log.warning("summary cannot read the notes, names are checked on the transcript: %s", e)
        return []


def _finish(
    draft: StructuredSummary, turns: list[Turn], notes: list[Note], model: str | None
) -> Summary:
    kept, dropped = drop_unsupported(draft, turns, notes)
    for problem in dropped:
        log.warning("summary dropped unsupported item: %s", problem)
    return Summary(render_markdown(kept), kept, tuple(dropped), model)


def _log_quotes(draft: StructuredSummary, problems: list[str], attempt: int) -> None:
    total = sum(1 for _ in cited(draft))
    log.info("summary quotes attempt=%d found=%d total=%d", attempt, total - len(problems), total)


def summarize_meeting(
    repo: MeetingRepository,
    meeting_id: MeetingId,
    summarizer: Summarizer,
    status: Callable[[str], None],
) -> Summary:
    """Summarizes a stored meeting and saves summary.md and summary.json (each
    atomically, through the repository). `status` gets the progress labels the app shows.

    Raises `SummaryError` when there is no transcript or no summary came back, and
    whatever `repo.load` raises for a missing or malformed meeting."""
    stored = repo.load(meeting_id)
    if stored.transcript is None:
        raise SummaryError(NO_TRANSCRIPT)
    meeting = stored.meeting
    transcript_md = encode_transcript(meeting.title, meeting.started_at, list(stored.transcript))
    notes_md = None if stored.notes is None else encode_notes(meeting.title, list(stored.notes))
    user = _user_names(repo, meeting_id)
    status("Summarizing with Claude")
    summary = summarizer.summarize(transcript_md, notes_md, meeting.attendees, user)
    repo.save_summary(meeting_id, summary)
    labels = remote_labels(stored.transcript)
    identities = () if summary.structured is None else summary.structured.speakers
    repo.save_speaker_names(meeting_id, name_speakers(labels, identities, meeting.attendees, user))
    status("Done")
    return summary


def remote_labels(turns: Iterable[Turn]) -> list[str]:
    """The transcript's "Them" labels, in order of first appearance."""
    labels = (format_speaker_label(t.speaker) for t in turns if t.speaker.side == "them")
    return list(dict.fromkeys(labels))


def _user_names(repo: MeetingRepository, meeting_id: MeetingId) -> dict[str, str]:
    """The labels the user named. An unreadable speakers.json only loses them."""
    try:
        names = repo.load_speaker_names(meeting_id)
    except (ValueError, OSError) as e:
        log.warning("cannot read speakers.json, summarizing without the user's names: %s", e)
        return {}
    return {n.label: n.name for n in names if n.source == "user"}
