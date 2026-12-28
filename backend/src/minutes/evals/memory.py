"""`minutes eval memory`: whether the chat still knows the start of a long conversation.

The conversation is the baseline's own answers to the question dataset, so its history is
real and costs nothing. Then come questions that point back to its first exchanges
(`fixtures/library/follow-ups.json`), each asked twice: with the digest and the last
exchanges (`rag/memory.py`), and with only the last 8 messages, which is what the chat read
before. Reported, not gated: it spends the owner's Claude subscription.
"""

import json
import logging
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Literal

import typer
from pydantic import BaseModel, ConfigDict, Field

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.domain.chat import Answer, Ask, ChatTurn, MeetingState, Moment, Outcome, Role
from minutes.domain.conversation import Conversation, Exchange, SavedSource, Status
from minutes.domain.library import Fact, Library, Question, QuestionKind
from minutes.evals.answer_judge import AnswerJudge, LLMAnswerJudge
from minutes.evals.answers import Verdict
from minutes.evals.answers_cli import STOPPED, JudgeModel, embedder, load_baseline, read_library
from minutes.evals.answers_json import AnswersRun
from minutes.evals.retrieval_cli import DEFAULT_LIBRARY, REPO
from minutes.fixtures.library import MEETINGS
from minutes.ports.embedder import Embedder
from minutes.ports.llm import LLMProvider
from minutes.rag.cli import stop_on_sigterm

FOLLOW_UPS = DEFAULT_LIBRARY / "follow-ups.json"
LAST_RUN = REPO / "evals" / "runs" / "memory" / "last-run.jsonl"  # gitignored
# What the chat read of a conversation before it had a memory.
OLD_MESSAGES, OLD_CHARS = 8, 1500
# The baseline's conversation is under the chat's own limit, so it is compacted at a lower one.
LIMIT_TOKENS = 6_000
DIGEST, CUT = "digest", "last 8 messages"
# One round is about 520,000.
MAX_TOKENS = 700_000


class _Model(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class FollowUpJson(_Model):
    id: str
    language: Literal["pt", "en"]
    text: str
    answer: str
    facts: Annotated[list[str], Field(min_length=1)]


class FollowUpsJson(_Model):
    schema_version: Literal[1]
    start: list[str]  # the dataset's questions the conversation begins with
    follow_ups: list[FollowUpJson]


@dataclass(frozen=True, slots=True)
class Result:
    round: int
    way: str
    question: Question
    outcome: Outcome | None  # None: it ended with an error
    text: str
    verdict: Verdict | None
    tokens: int
    seconds: float

    @property
    def right(self) -> bool:
        v = self.verdict
        return v is not None and not v.contradictions and len(v.stated) == len(self.question.facts)


def decode_follow_ups(text: str) -> tuple[list[str], list[Question]]:
    """Raises ValueError."""
    model = FollowUpsJson.model_validate_json(text)
    return model.start, [
        Question(
            f.id,
            QuestionKind.DECISION,
            f.language,
            None,
            f.text,
            f.answer,
            tuple(Fact(fact, ()) for fact in f.facts),
        )
        for f in model.follow_ups
    ]


def conversation_of(baseline: AnswersRun, library: Library, start: Sequence[str]) -> Conversation:
    """The baseline's first round as one conversation: `start`, then all the others."""
    replies = {g.question.id: g for g in baseline.rounds()[0]}
    if missing := [i for i in start if i not in replies]:
        raise ValueError(f"the baseline has no answer to {', '.join(missing)}")
    exchanges = [
        Exchange(
            i,
            replies[i].question.text,
            library.asked_at,
            Status.DONE,
            text=replies[i].reply.text,
            sources=tuple(
                SavedSource(n, s.meeting, s.meeting, MeetingState.SEARCHABLE, "", None, s.start_ms)
                for n, s in enumerate(replies[i].reply.sources, 1)
            ),
        )
        for i in [*start, *(i for i in replies if i not in start)]
    ]
    return Conversation("eval", tuple(exchanges))


def grown(llm: LLMProvider, whole: Conversation) -> Conversation:
    """The conversation compacted as it would have been, after each answer."""
    from minutes.rag import memory

    so_far = replace(whole, exchanges=())
    for exchange in whole.exchanges:
        so_far = replace(so_far, exchanges=(*so_far.exchanges, exchange))
        if compacted := memory.compact(llm, so_far, limit=LIMIT_TOKENS):
            so_far = replace(so_far, compacted=compacted)
    return so_far


def cut(question: str, conversation: Conversation) -> Ask:
    turns = [
        turn
        for e in conversation.exchanges
        for turn in (
            ChatTurn(Role.USER, e.question[:OLD_CHARS]),
            ChatTurn(
                Role.ASSISTANT,
                e.text[:OLD_CHARS],
                tuple(Moment(s.meeting_id, s.start_ms) for s in e.sources),
            ),
        )
    ]
    return Ask(question, history=tuple(turns[-OLD_MESSAGES:]))


def run_memory(
    library: Library,
    baseline: AnswersRun,
    follow_ups: tuple[list[str], list[Question]],
    rounds: int,
    chat: LLMProvider,
    judge_llm: LLMProvider,
    model_of_search: AbstractContextManager[Embedder],
    max_tokens: int,
    save: Callable[[dict[str, object]], None],
) -> tuple[list[Result], int]:
    """The answers, and all the tokens spent. Raises one of `STOPPED`."""
    from minutes.evals.answers_run import Meter, index_meetings
    from minutes.rag import memory
    from minutes.rag.agent import AgentError
    from minutes.rag.chat import answerer

    start, questions = follow_ups
    whole = conversation_of(baseline, library, start)
    results: list[Result] = []
    used = 0
    with tempfile.TemporaryDirectory() as folder, model_of_search as embedder_:
        recordings = Path(folder) / "meetings"
        shutil.copytree(DEFAULT_LIBRARY / MEETINGS, recordings)
        index_meetings(recordings, embedder_)
        for n in range(1, rounds + 1):
            typer.echo(f"STATUS Round {n} of {rounds}: compacting the conversation")
            meter = Meter(chat, max_tokens, used)
            conversation = grown(meter, whole)
            used = meter.tokens
            if conversation.compacted is None:
                raise ValueError("the conversation was not compacted: there is nothing to measure")
            digest = conversation.compacted
            save({"round": n, "through": digest.through, "digest": digest.digest.text})
            for q in questions:
                for way, ask in (
                    (DIGEST, memory.with_memory(q.text, conversation)),
                    (CUT, cut(q.text, conversation)),
                ):
                    typer.echo(f"STATUS Round {n} of {rounds}: {q.id}, {way} ({used:,} tokens)")
                    meter = Meter(chat, max_tokens, used)
                    began = time.monotonic()
                    answer, error = None, None
                    try:
                        answers = answerer(recordings, embedder_, meter, library.asked_at)
                        for event in answers(ask, threading.Event()):
                            if isinstance(event, Answer):
                                answer = event
                    except AgentError as e:  # what a person would get too
                        error = str(e)
                    seconds, tokens = time.monotonic() - began, meter.tokens - used
                    verdict = None
                    grader = Meter(judge_llm, max_tokens, meter.tokens)
                    if answer is not None and answer.outcome is Outcome.ANSWERED:
                        judge: AnswerJudge = LLMAnswerJudge(grader)
                        verdict = judge.judge(q, answer.text)
                    used = grader.tokens
                    result = Result(
                        n,
                        way,
                        q,
                        answer.outcome if answer else None,
                        answer.text if answer else (error or "no answer"),
                        verdict,
                        tokens,
                        seconds,
                    )
                    results.append(result)
                    save(_row(result))
    return results, used


def _row(r: Result) -> dict[str, object]:
    return {
        "round": r.round,
        "way": r.way,
        "question": r.question.id,
        "right": r.right,
        "outcome": r.outcome,
        "text": r.text,
        "contradictions": list(r.verdict.contradictions) if r.verdict else [],
        "tokens": r.tokens,
        "seconds": round(r.seconds, 1),
    }


def report_lines(results: Sequence[Result]) -> list[str]:
    lines = [f"{'':<18}{'right':>10}{'tokens':>10}{'seconds':>10}"]
    for way in (DIGEST, CUT):
        of = [r for r in results if r.way == way]
        right = f"{sum(r.right for r in of)} of {len(of)}"
        tokens = sum(r.tokens for r in of) / len(of)
        seconds = sum(r.seconds for r in of) / len(of)
        lines.append(f"{way:<18}{right:>10}{tokens:>10,.0f}{seconds:>10.1f}")
    wrong = [f"  {r.question.id} (round {r.round}), {r.way}" for r in results if not r.right]
    return [*lines, "", "Wrong answers:", *wrong] if wrong else lines


def memory(
    only: Annotated[
        list[str] | None, typer.Argument(help="Follow-up ids, to look at a few. Default: all.")
    ] = None,
    rounds: Annotated[int, typer.Option(min=1, help="Times every question is asked.")] = 1,
    judge_model: JudgeModel = None,
    max_tokens: Annotated[
        int, typer.Option(min=1, help="Stop past this many tokens a round.")
    ] = MAX_TOKENS,
) -> None:
    """Ask the chat questions about the start of a long conversation, with its memory and
    with the last 8 messages alone. Reported, not gated. The answers and the digest are in
    evals/runs/memory/last-run.jsonl."""
    from minutes.rag.chat import chat_llm

    stop_on_sigterm()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    try:
        library = read_library()
        baseline = load_baseline(library)
        if baseline is None:
            raise ValueError("there is no baseline of answers: minutes eval answers --save")
        start, questions = decode_follow_ups(FOLLOW_UPS.read_text(encoding="utf-8"))
        if unknown := set(only or ()) - {q.id for q in questions}:
            raise ValueError(f"no follow-up {', '.join(sorted(unknown))}")
        follow_ups = start, [q for q in questions if not only or q.id in only]
        LAST_RUN.parent.mkdir(parents=True, exist_ok=True)
        with LAST_RUN.open("w", encoding="utf-8") as file:

            def save(row: dict[str, object]) -> None:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
                file.flush()

            results, used = run_memory(
                library,
                baseline,
                follow_ups,
                rounds,
                chat_llm(),
                ClaudeCLI(model=judge_model, safe_mode=True),
                embedder(),
                max_tokens * rounds,
                save,
            )
    except STOPPED as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo("")
    for line in [*report_lines(results), "", f"{used:,} tokens in all"]:
        typer.echo(line)
