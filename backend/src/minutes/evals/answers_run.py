"""Asks the real chat the question dataset, and has its answers judged.

A round is every question once, one at a time, so that the times are the ones a person
alone with the app would see. Next to it, the questions asked inside a meeting are also
answered with that whole meeting in the prompt and no search: the comparison the PRD (#26)
asks for.

It runs on the owner's subscription, so nothing is paid for twice: every answer is written
to a progress file as it comes, and a run that stops, at a usage limit for example, goes on
from there. `max_tokens` stops it before the limit does, and counts only what this run spends.
"""

import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path

from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.domain.chat import Answer, Ask, Step, TextPiece
from minutes.domain.library import Library, Question
from minutes.evals.answer_judge import AnswerJudge
from minutes.evals.answers import (
    Graded,
    OverBudget,
    Reply,
    Row,
    Usage,
    cite,
    compared,
    needs_judge,
)
from minutes.ports.embedder import Embedder
from minutes.ports.llm import LLMProvider, LLMRequest, LLMResponse
from minutes.rag import prompts
from minutes.rag.agent import AgentError
from minutes.rag.chat import answerer
from minutes.rag.citations import CitationFilter
from minutes.rag.indexing import refresh_index

# What the whole-meeting answer reads, in this order.
MEETING_FILES = {"transcript.md": "transcript", "notes.md": "user's notes", "summary.md": "summary"}
ANY_NUMBER = range(1, 1000)  # every number a citation can have (`rag/citations.py`)


class Meter:
    """An `LLMProvider` that counts what goes through it, and stops at a limit."""

    def __init__(self, llm: LLMProvider, max_tokens: int | None = None, used: int = 0) -> None:
        self._llm = llm
        self._max_tokens = max_tokens
        self.tokens = used
        self.calls = 0
        self.models: set[str] = set()
        self.written = ""  # the last streamed answer, before its citations are checked

    def complete(self, request: LLMRequest) -> LLMResponse:
        self._check()
        return self._counted(self._llm.complete(request))

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        self._check()
        response = self._counted(self._llm.stream(request, on_text))
        self.written = response.text
        return response

    def _check(self) -> None:
        if self._max_tokens is not None and self.tokens >= self._max_tokens:
            raise OverBudget(f"stopped at the limit of {self._max_tokens:,} tokens")

    def _counted(self, response: LLMResponse) -> LLMResponse:
        self.calls += 1
        self.tokens += (response.input_tokens or 0) + (response.output_tokens or 0)
        if response.model:
            self.models.add(response.model)
        return response


def ask_all(
    library: Library,
    meetings: Path,
    questions: Sequence[Question],
    rounds: int,
    chat: LLMProvider,
    judge_with: Callable[[LLMProvider], AnswerJudge],
    judge_llm: LLMProvider,
    embedder: AbstractContextManager[Embedder],
    done: Sequence[Row] = (),
    save: Callable[[Row], None] = lambda _: None,
    max_tokens: int | None = None,
    status: Callable[[str], None] = lambda _: None,
) -> tuple[list[Row], set[str], set[str]]:
    """The rows, `done` ones included, and the models that answered and judged this time.

    Raises `OverBudget`, `LLMError`, `AnswerJudgeError`, `EmbedderError` and the index's
    errors; everything given to `save` until then can come back as `done`."""
    rows = {r.key: r for r in done}
    left = [
        (n, whole, q)
        for n in range(1, rounds + 1)
        for q in questions
        for whole in (False, True)
        if (not whole or compared(q)) and (n, whole, q.id) not in rows
    ]
    used = 0  # this time: with the earlier ones, going on would stop at the same place again
    chat_models: set[str] = set()
    judge_models: set[str] = set()
    # In a copy, because the index is a file among the meetings.
    with tempfile.TemporaryDirectory() as folder, embedder as model:
        recordings = Path(folder) / "meetings"
        shutil.copytree(meetings, recordings, ignore=shutil.ignore_patterns(f"{INDEX_NAME}*"))
        if any(not whole for _, whole, _ in left):
            index_meetings(recordings, model)
        for place, (n, whole, q) in enumerate(left, 1):
            how = " with the whole meeting" if whole else ""
            status(f"Round {n} of {rounds}: {q.id}{how} ({place}/{len(left)}, {used:,} tokens)")
            meter = Meter(chat, max_tokens, used)
            reply = (
                ask_whole(meter, recordings, q, library.asked_at)
                if whole
                else ask_chat(meter, recordings, model, q, library.asked_at)
            )
            grader = Meter(judge_llm, max_tokens, meter.tokens)
            verdict = judge_with(grader).judge(q, reply.text) if needs_judge(q, reply) else None
            row = Row(n, whole, Graded(q, reply, verdict), grader.tokens - meter.tokens)
            used = grader.tokens
            chat_models |= meter.models
            judge_models |= grader.models
            rows[row.key] = row
            save(row)
    return sorted(rows.values(), key=lambda r: r.key[:2]), chat_models, judge_models


def index_meetings(recordings: Path, embedder: Embedder) -> None:
    path = recordings / INDEX_NAME
    with SqliteIndex.create_or_open(path, embedder.id, embedder.dimensions) as index:
        report = refresh_index(LocalFolderRepository(recordings), index, embedder, lambda _: None)
    if broken := [*report.unreadable, *report.outdated]:
        raise ValueError(f"cannot index {', '.join(broken)}: run minutes fixtures check")


def ask_chat(
    meter: Meter, recordings: Path, embedder: Embedder, question: Question, now: datetime
) -> Reply:
    before, started = meter.tokens, time.monotonic()
    tools: list[str] = []
    first: float | None = None
    answer: Answer | None = None
    error = None
    ask = answerer(recordings, embedder, meter, now)
    try:
        for event in ask(Ask(question.text, question.scope), threading.Event()):
            match event:
                case Step():
                    tools.append(event.tool)
                case TextPiece():
                    first = first or time.monotonic() - started
                case Answer():
                    answer = event
    except AgentError as e:  # what a person would get too, so it counts as a wrong answer
        error = str(e)
    usage = Usage(meter.calls, meter.tokens - before, time.monotonic() - started, first)
    if answer is None:
        return Reply(None, "", (), 0, tuple(tools), usage, error or "the chat gave no answer")
    return Reply(
        answer.outcome,
        answer.text,
        tuple(cite(s, question) for s in answer.sources),
        len(_numbers(meter.written)) - len(answer.sources),
        tuple(tools),
        usage,
    )


def ask_whole(meter: Meter, recordings: Path, question: Question, now: datetime) -> Reply:
    """The chat's own answer step, given the meeting's files instead of search results."""
    assert question.scope is not None
    folder = recordings / question.scope
    meeting = LocalFolderRepository(recordings).load(question.scope).meeting
    parts = [
        f"[{i}] {name} of “{meeting.title}”\n{(folder / file).read_text(encoding='utf-8').strip()}"
        for i, (file, name) in enumerate(MEETING_FILES.items(), 1)
        if (folder / file).exists()
    ]
    about = f"“{meeting.title}”, {meeting.started_at.astimezone(now.tzinfo):%a %Y-%m-%d %H:%M}"
    context = prompts.context(Ask(question.text, question.scope), now, about)
    before, started = meter.tokens, time.monotonic()
    first: list[float] = []
    text = meter.stream(
        LLMRequest(
            prompt=f"{context}\n\n{prompts.results(parts)}",
            system=prompts.ANSWER,
            purpose="answer",
        ),
        lambda _: first or first.append(time.monotonic() - started),
    ).text
    citations = CitationFilter(ANY_NUMBER)
    shown = citations.feed(text) + citations.finish()
    # Its three sources have no moments, so its citations are not scored.
    usage = Usage(
        meter.calls,
        meter.tokens - before,
        time.monotonic() - started,
        first[0] if first else None,
    )
    return Reply(citations.outcome, shown, (), 0, (), usage)


def _numbers(written: str) -> list[int]:
    citations = CitationFilter(ANY_NUMBER)
    citations.feed(written)
    citations.finish()
    return citations.cited
