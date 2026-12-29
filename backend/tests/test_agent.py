"""The whole graph over the dataset's meetings, with a scripted LLM."""

import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import langsmith.utils
import pytest

from chat_fakes import NOW, ScriptedLLM, number_of, tools
from minutes.adapters.sqlite_index import SqliteIndex
from minutes.domain.chat import (
    Answer,
    Ask,
    ChatEvent,
    ChatTurn,
    MeetingState,
    Moment,
    Outcome,
    ReadAround,
    Role,
    SearchPassages,
    Spent,
    Step,
    TextPiece,
)
from minutes.domain.chunk import ChunkKind
from minutes.formats.agent_json import decision_schema, decode_decision
from minutes.ports.llm import LLMCancelled, LLMError, LLMRequest, LLMResponse
from minutes.rag.agent import MAX_CALLS, MAX_ROUNDS, AgentError, answer_question
from minutes.rag.prompts import calendar

ARCHITECTURE = "2026-10-09-architecture-review"
CORVO = "2026-10-14-interview-corvo"
LUMEN = "2026-10-08-interview-lumen"
RENATA = "2026-10-20-one-on-one-renata"
NO_SUMMARY = "2026-10-29-harbor-sync"


class Chat:
    def __init__(self, library: Path, library_index: SqliteIndex) -> None:
        self._library, self._index = library, library_index
        self.events: list[ChatEvent] = []

    def __call__(self, llm: ScriptedLLM, question: str, **ask: Any) -> Answer:
        request = Ask(question, **ask)
        found = tools(self._library, self._index, request.meeting_id)
        self.events = list(answer_question(llm, found, request, NOW))
        answer = self.events[-1]
        assert isinstance(answer, Answer)
        assert "".join(e.text for e in self.events if isinstance(e, TextPiece)) == answer.text
        return answer


@pytest.fixture
def chat(library: Path, library_index: SqliteIndex) -> Chat:
    return Chat(library, library_index)


# --- the PRD's question table ---


def test_counts_meetings_of_a_period(chat: Chat) -> None:
    week = {"tool": "list_meetings", "since": "2026-10-26", "until": "2026-11-01"}

    def answer(request: LLMRequest) -> str:
        assert "3 meetings in total." in request.prompt
        assert "This week: 2026-10-26 to 2026-11-01" in request.prompt
        return "Three [1][2][3]."

    found = chat(ScriptedLLM([[week]], answer), "How many meetings did I have this week?")
    assert [s.meeting_id for s in found.sources] == [
        NO_SUMMARY,
        "2026-10-28-incident-review",
        "2026-10-27-daily",
    ]
    assert found.sources[0].state is MeetingState.NOT_SUMMARIZED
    assert found.outcome is Outcome.ANSWERED


def test_lists_what_tells_the_type_of_a_meeting(chat: Chat) -> None:
    def answer(request: LLMRequest) -> str:
        first = number_of(request.prompt, "id: 2026-10-05-sprint-14-planning")
        second = number_of(request.prompt, "id: 2026-10-19-sprint-15-planning")
        return f"Two: [{first}] and [{second}]."

    found = chat(ScriptedLLM([[{"tool": "list_meetings"}]], answer), "Which were planning?")
    assert found.text == "Two: [1] and [2]."
    assert [s.kind for s in found.sources] == [None, None]


def test_finds_the_meeting_then_searches_inside_it(chat: Chat) -> None:
    def inside(request: LLMRequest) -> str:
        assert f"id: {LUMEN}" in request.prompt
        return (
            '{"calls": [{"tool": "search_passages", "text": "próximos passos CTO", '
            f'"meeting_id": "{LUMEN}"}}]}}'
        )

    llm = ScriptedLLM(
        [[{"tool": "list_meetings", "since": "2026-10-01", "until": "2026-10-31"}], inside],
        lambda r: f"Sim [{number_of(r.prompt, 'said in the meeting')}].",
    )
    found = chat(llm, "Na entrevista da Lumen, explicaram os próximos passos?")
    assert [s.meeting_id for s in found.sources] == [LUMEN]
    assert found.sources[0].kind is ChunkKind.SPEECH
    assert llm.purposes() == ["decide", "decide", "decide", "answer"]
    assert [e.tool for e in chat.events if isinstance(e, Step)] == [
        "list_meetings",
        "search_passages",
    ]


def test_reads_what_follows_a_passage(chat: Chat) -> None:
    def after(request: LLMRequest) -> str:
        source = number_of(request.prompt, "said in the meeting")
        return f'{{"calls": [{{"tool": "read_around", "source": {source}, "after": 2}}]}}'

    search = {"tool": "search_passages", "text": "partição", "kinds": ["speech"]}
    llm = ScriptedLLM([[search], after], lambda r: f"Yes [{number_of(r.prompt, 'Davi')}].")
    found = chat(llm, "O que o Davi falou depois?", meeting_id=ARCHITECTURE)
    assert found.sources[0].meeting_id == ARCHITECTURE
    assert found.sources[0].start_ms is not None


def test_reads_the_action_items(chat: Chat) -> None:
    llm = ScriptedLLM(
        [[{"tool": "read_summary", "meeting_id": RENATA}]],
        lambda r: f"A plan [{number_of(r.prompt, 'action item from the summary')}].",
    )
    found = chat(llm, "What did I promise Renata?")
    assert found.sources[0].kind is ChunkKind.ACTION_ITEM


# --- guardrail and missing answers ---


def test_general_knowledge_is_refused_without_a_tool(chat: Chat) -> None:
    llm = ScriptedLLM(answer="[off_topic] Só respondo sobre as suas reuniões.")
    found = chat(llm, "Qual é a capital da Austrália?")
    assert found == Answer("Só respondo sobre as suas reuniões.", Outcome.REFUSED, ())
    assert llm.purposes() == ["decide", "answer"]


def test_a_missing_answer_is_said_to_be_missing(chat: Chat) -> None:
    llm = ScriptedLLM(
        [[{"tool": "search_passages", "text": "salário"}]], "[not_found] It was not said."
    )
    assert chat(llm, "Qual é a faixa salarial?", meeting_id=LUMEN).outcome is Outcome.NOT_FOUND


def test_the_chat_of_a_meeting_without_a_summary_goes_straight_to_the_answer(chat: Chat) -> None:
    llm = ScriptedLLM(answer="[not_found] Summarize it first [1].")
    found = chat(llm, "Who should Priya call?", meeting_id=NO_SUMMARY)
    assert llm.purposes() == ["answer"]
    assert "no summary yet" in llm.requests[0].prompt
    assert found.sources[0].state is MeetingState.NOT_SUMMARIZED


# --- citations ---


def test_a_citation_of_nothing_is_not_shown(chat: Chat) -> None:
    llm = ScriptedLLM([[{"tool": "read_summary", "meeting_id": RENATA}]], "Yes [2], sure [999].")
    found = chat(llm, "Did she?")
    assert found.text == "Yes [1], sure."
    assert [s.number for s in found.sources] == [1]


# --- the loop ---


def test_several_calls_run_in_one_step_up_to_a_limit(chat: Chat) -> None:
    calls = [{"tool": "search_passages", "text": f"word{i}"} for i in range(MAX_CALLS + 3)]
    llm = ScriptedLLM([calls])
    chat(llm, "?")
    assert len([e for e in chat.events if isinstance(e, Step)]) == MAX_CALLS
    assert llm.purposes() == ["decide", "decide", "answer"]


def test_the_steps_are_limited(chat: Chat) -> None:
    llm = ScriptedLLM([[{"tool": "list_meetings"}]] * 50)
    chat(llm, "?")
    assert llm.purposes() == ["decide"] * MAX_ROUNDS + ["answer"]


def test_a_decision_that_cannot_be_read_costs_a_step(chat: Chat) -> None:
    llm = ScriptedLLM(["not json", [{"tool": "list_meetings"}]])
    chat(llm, "?")
    assert llm.purposes() == ["decide", "decide", "decide", "answer"]
    assert "not valid" in llm.requests[1].prompt
    broken = ScriptedLLM(["{}"] * 50)
    chat(broken, "?")
    assert broken.purposes() == ["decide"] * MAX_ROUNDS + ["answer"]


def test_a_follow_up_knows_what_was_said_and_where(chat: Chat) -> None:
    history = (
        ChatTurn(Role.USER, "When is the pilot?"),
        ChatTurn(Role.ASSISTANT, "On Tuesday [1].", (Moment(RENATA, 65_000),)),
    )
    llm = ScriptedLLM()
    chat(llm, "And who said it?", history=history)
    assert f"Minutes: On Tuesday. (from: {RENATA} at 00:01:05)" in llm.requests[0].prompt


def test_each_call_gets_the_time_that_is_left(chat: Chat) -> None:
    llm = ScriptedLLM()
    chat(llm, "?")
    assert all(r.timeout_s is not None and 0 < r.timeout_s <= 120 for r in llm.requests)


def test_a_question_that_takes_too_long_ends(library: Path, library_index: SqliteIndex) -> None:
    with pytest.raises(AgentError, match="too long"):
        list(
            answer_question(
                ScriptedLLM(), tools(library, library_index), Ask("?"), NOW, timeout_s=0
            )
        )


def test_a_call_cut_by_the_deadline_says_the_question_took_too_long(
    library: Path, library_index: SqliteIndex
) -> None:
    def slow(request: LLMRequest) -> str:
        time.sleep(0.3)
        raise LLMError("claude -p timed out after 0 s")

    events = answer_question(
        ScriptedLLM(answer=slow), tools(library, library_index), Ask("?"), NOW, timeout_s=0.2
    )
    with pytest.raises(AgentError, match="too long"):
        list(events)


def test_an_llm_error_reaches_the_caller(chat: Chat) -> None:
    def fail(_: LLMRequest) -> str:
        raise LLMError("not signed in")

    with pytest.raises(LLMError, match="not signed in"):
        chat(ScriptedLLM(answer=fail), "?")


def test_an_answer_that_did_not_stream_is_still_shown(chat: Chat) -> None:
    class Late(ScriptedLLM):
        def stream(self, request, on_text):  # type: ignore[no-untyped-def]
            return super().stream(request, lambda _: None)

    assert chat(Late(answer="Friday [42]."), "?").text == "Friday."


def test_an_empty_answer_is_an_error(chat: Chat) -> None:
    with pytest.raises(AgentError, match="empty"):
        chat(ScriptedLLM(answer=" [77] "), "?")


def test_a_cancel_stops_before_the_next_tool(library: Path, library_index: SqliteIndex) -> None:
    cancel = threading.Event()

    def decide(_: LLMRequest) -> str:
        cancel.set()
        return '{"calls": [{"tool": "list_meetings"}]}'

    llm = ScriptedLLM([decide])
    with pytest.raises(LLMCancelled):
        list(answer_question(llm, tools(library, library_index), Ask("?"), NOW, cancel))
    assert llm.purposes() == ["decide"]


def test_closing_the_answer_cancels_the_call_that_is_running(
    library: Path, library_index: SqliteIndex
) -> None:
    stopped = threading.Event()

    class Waiting(ScriptedLLM):
        def stream(self, request, on_text):  # type: ignore[no-untyped-def]
            on_text("First ")
            assert request.cancel.wait(10)
            stopped.set()
            raise LLMCancelled("cancelled")

    events = answer_question(Waiting(), tools(library, library_index), Ask("?"), NOW)
    assert next(events) == TextPiece("First")
    events.close()
    assert stopped.wait(10)


def test_langsmith_stays_off_whatever_the_environment_says(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING_V2"):
        monkeypatch.setenv(name, "true")
    langsmith.utils.get_env_var.cache_clear()
    seen: list[bool | str] = []

    def answer(_: LLMRequest) -> str:
        seen.append(langsmith.utils.tracing_is_enabled())
        return "Ok."

    try:
        chat(ScriptedLLM(answer=answer), "?")
    finally:
        monkeypatch.undo()
        langsmith.utils.get_env_var.cache_clear()
    assert seen == [False]


# --- what the model is given ---


def test_the_calendar_knows_the_periods() -> None:
    text = calendar(datetime.fromisoformat("2027-01-03T09:00:00+00:00"))
    assert "Now: Sunday 2027-01-03 09:00" in text
    assert "Yesterday: 2027-01-02\n" in text
    assert "This week: 2026-12-28 to 2027-01-03" in text
    assert "Last week: 2026-12-21 to 2026-12-27" in text
    assert "This month: 2027-01-01 to 2027-01-31" in text
    assert "Last month: 2026-12-01 to 2026-12-31" in text


def test_a_decision_becomes_calls() -> None:
    calls = decode_decision(
        '{"calls": [{"tool": "search_passages", "text": "a", "person": " ", "kinds": ["note"],'
        ' "since": "2026-10-01"}, {"tool": "read_around", "source": 3}]}'
    )
    assert calls == (
        SearchPassages("a", kinds=frozenset({ChunkKind.NOTE}), since=NOW.date().replace(day=1)),
        ReadAround(3, 0, 2),
    )
    assert decision_schema()["type"] == "object"
    for bad in ("", "{}", '{"calls": [{"tool": "shell"}]}'):
        with pytest.raises(ValueError):
            decode_decision(bad)


def test_tells_what_each_call_spent(library: Path, library_index: SqliteIndex) -> None:
    class Counting(ScriptedLLM):
        def complete(self, request: LLMRequest) -> LLMResponse:
            return replace(super().complete(request), input_tokens=10, output_tokens=1)

        def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
            return replace(super().stream(request, on_text), input_tokens=20, output_tokens=2)

    events = list(answer_question(Counting(), tools(library, library_index), Ask("?"), NOW))
    assert [e.tokens for e in events if isinstance(e, Spent)] == [11, 22]
    assert isinstance(events[-1], Answer)
