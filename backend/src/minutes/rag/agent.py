"""The agent that answers a question about the meetings: a LangGraph graph over the
`LLMProvider` port.

    decide ──calls──> tools ──> decide ... ──no calls, or no steps left──> answer ──> check

`decide` is one structured LLM call that picks the tools to run, several at once when
they do not depend on each other. `tools` runs them in code. `answer` is one streamed LLM
call, whose citations are checked as they arrive, and `check` says what the answer rests on.

The provider keeps no session, so each call gets everything again; that keeps the graph
the same whatever runs the model.
"""

import logging
import operator
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, fields, replace
from datetime import datetime
from typing import Annotated, Any, TypedDict

import langsmith
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from minutes.domain.chat import (
    Answer,
    Ask,
    ChatEvent,
    ListMeetings,
    MeetingState,
    Outcome,
    Spent,
    TextPiece,
    ToolCall,
)
from minutes.formats.agent_json import decision_schema, decode_decision
from minutes.ports.llm import LLMCancelled, LLMError, LLMProvider, LLMRequest, LLMResponse
from minutes.rag import prompts
from minutes.rag.citations import CitationFilter
from minutes.rag.tools import MeetingTools

# LangGraph brings LangSmith, which sends every step, meeting text included, to a cloud
# service when an environment variable asks for it. This wins over the variable.
langsmith.configure(enabled=False)

log = logging.getLogger(__name__)

# Rounds of tools before the agent has to answer with what it has. The longest question in
# the PRD takes three: find the meeting, search in it, read around the passage.
MAX_ROUNDS = 4
MAX_CALLS = 5  # per round
# For the whole question, which past it ends with an error. It usually takes under 20 s
# (Decision Log, #125).
TIMEOUT_S = 120
TOO_LONG = "This question took too long"


class AgentError(RuntimeError):
    """No answer, with a reason for the user."""


@dataclass(frozen=True, slots=True)
class _Context:
    """What the nodes need and never change, so it stays out of the graph's state."""

    llm: LLMProvider
    tools: MeetingTools
    message: str  # the part of the prompt every step repeats
    deadline: float
    cancel: threading.Event

    def request(self, system: str, steps: list[str], purpose: str, **more: Any) -> LLMRequest:
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise AgentError(TOO_LONG)
        return LLMRequest(
            prompt=f"{self.message}\n\n{prompts.results(steps)}",
            system=system,
            purpose=purpose,
            timeout_s=left,
            cancel=self.cancel,
            **more,
        )

    @contextmanager
    def in_time(self) -> Iterator[None]:
        """A call the deadline cut short says so, and not after how many seconds."""
        try:
            yield
        except LLMError as e:
            if time.monotonic() >= self.deadline:
                raise AgentError(TOO_LONG) from e
            raise


class _State(TypedDict):
    steps: Annotated[list[str], operator.add]  # what each call returned, for the model
    rounds: int
    calls: tuple[ToolCall, ...]
    decided: bool  # the last decision could be read
    text: str
    citations: CitationFilter | None


def _decide(state: _State, runtime: Runtime[_Context]) -> dict[str, Any]:
    left = MAX_ROUNDS - state["rounds"]
    system = prompts.DECIDE.format(
        max_calls=MAX_CALLS, rounds_left="1 step" if left == 1 else f"{left} steps"
    )
    request = runtime.context.request(
        system, state["steps"], "decide", json_schema=decision_schema()
    )
    with runtime.context.in_time():
        answer = runtime.context.llm.complete(request)
    _spent(answer, runtime)
    try:
        calls = decode_decision(answer.text)
    except ValueError as e:
        # Costs a round, so a model that never gets it right still ends.
        log.warning("the decision is not valid: %s", e)
        problem = f"## Your last decision was not valid JSON for the schema\n{e}"
        return {
            "calls": (),
            "decided": False,
            "steps": [problem],
            "rounds": state["rounds"] + 1,
        }
    return {"calls": tuple(dict.fromkeys(calls))[:MAX_CALLS], "decided": True}


def _spent(response: LLMResponse, runtime: Runtime[_Context]) -> None:
    if response.tokens:
        runtime.stream_writer(Spent(response.tokens))


def _tools(state: _State, runtime: Runtime[_Context]) -> dict[str, Any]:
    done = []
    for call in state["calls"]:
        if runtime.context.cancel.is_set():
            raise LLMCancelled("cancelled")
        runtime.stream_writer(runtime.context.tools.step(call))
        done.append(f"## {_described(call)}\n{runtime.context.tools.run(call)}")
    return {"steps": done, "rounds": state["rounds"] + 1}


def _answer(state: _State, runtime: Runtime[_Context]) -> dict[str, Any]:
    citations = CitationFilter(runtime.context.tools.sources)
    shown: list[str] = []

    def show(text: str) -> None:
        if text:
            shown.append(text)
            runtime.stream_writer(TextPiece(text))

    request = runtime.context.request(prompts.ANSWER, state["steps"], "answer")
    pieces: list[str] = []

    def on_text(piece: str) -> None:
        pieces.append(piece)
        show(citations.feed(piece))

    with runtime.context.in_time():
        response = runtime.context.llm.stream(request, on_text)
    _spent(response, runtime)
    if not pieces:  # a provider that gave the answer only at the end
        show(citations.feed(response.text))
    show(citations.finish())
    return {"text": "".join(shown), "citations": citations}


def _check(state: _State, runtime: Runtime[_Context]) -> dict[str, Any]:
    citations = state["citations"]
    assert citations is not None  # `_answer` ran
    if not state["text"].strip():
        raise AgentError("The model gave an empty answer")
    outcome = citations.outcome
    if citations.dropped:
        log.warning("citations of nothing a tool returned: %s", citations.dropped)
    if outcome is Outcome.ANSWERED and not citations.cited:
        log.warning("the answer cites nothing")
    known = runtime.context.tools.sources
    sources = tuple(replace(known[n], number=i) for i, n in enumerate(citations.cited, 1))
    runtime.stream_writer(Answer(state["text"], outcome, sources))
    return {}


def _after_decide(state: _State) -> str:
    if state["calls"]:
        return "tools"
    return "answer" if state["decided"] else _after_tools(state)


def _after_tools(state: _State) -> str:
    return "decide" if state["rounds"] < MAX_ROUNDS else "answer"


def _start(state: _State) -> str:
    # With a result already there, no tool can add to it (see `answer_question`).
    return "answer" if state["steps"] else "decide"


def _described(call: ToolCall) -> str:
    given = {f.name: getattr(call, f.name) for f in fields(call)}
    shown = [
        f"{name}={', '.join(sorted(value)) if isinstance(value, frozenset) else value}"
        for name, value in given.items()
        if value is not None and value != frozenset()
    ]
    return f"{type(call).__name__}({'; '.join(shown)})"


def _build() -> Any:
    graph = StateGraph(_State, context_schema=_Context)
    graph.add_node("decide", _decide)
    graph.add_node("tools", _tools)
    graph.add_node("answer", _answer)
    graph.add_node("check", _check)
    graph.add_conditional_edges(START, _start, ["decide", "answer"])
    graph.add_conditional_edges("decide", _after_decide, ["decide", "tools", "answer"])
    graph.add_conditional_edges("tools", _after_tools, ["decide", "answer"])
    graph.add_edge("answer", "check")
    graph.add_edge("check", END)
    return graph.compile()


GRAPH = _build()


def answer_question(
    llm: LLMProvider,
    tools: MeetingTools,
    ask: Ask,
    now: datetime,
    cancel: threading.Event | None = None,
    timeout_s: float = TIMEOUT_S,
) -> Iterator[ChatEvent]:
    """The steps, the answer piece by piece, and last the whole `Answer`. Setting `cancel`,
    or closing the iterator, stops the LLM call that is running.

    Raises `AgentError`, `LLMError`, `LLMCancelled`, `EmbedderError` and the index's errors."""
    if not ask.question.strip():
        raise AgentError("The question is empty")
    cancel = cancel or threading.Event()
    steps: list[str] = []
    scope_line = None
    if ask.meeting_id is not None:
        scope_line = tools.run(ListMeetings())
        if tools.state(ask.meeting_id) is not MeetingState.SEARCHABLE:
            steps = [scope_line]
    context = _Context(
        llm=llm,
        tools=tools,
        message=prompts.context(ask, now, scope_line),
        deadline=time.monotonic() + timeout_s,
        cancel=cancel,
    )
    start: _State = {
        "steps": steps,
        "rounds": 0,
        "calls": (),
        "decided": True,
        "text": "",
        "citations": None,
    }
    events = GRAPH.stream(start, context=context, stream_mode="custom")
    try:
        # Not `yield from`, which would close the graph before the `except` runs.
        for event in events:  # noqa: UP028
            yield event
    except (GeneratorExit, KeyboardInterrupt, SystemExit):
        # Closing the graph waits for the step that is running, so it is stopped first. Not
        # on an error, which the caller has to tell from a cancel.
        cancel.set()
        raise
