"""What the model reads of a long conversation."""

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from minutes.domain.chat import Ask, Digest, MeetingState, Moment
from minutes.domain.conversation import Compacted, Conversation, Exchange, SavedSource
from minutes.ports.llm import LLMRequest, LLMResponse
from minutes.rag import prompts
from minutes.rag.memory import (
    KEPT,
    LIMIT_TOKENS,
    MOST_TOKENS,
    READ_TOKENS,
    compact,
    tokens,
    with_memory,
)

NOW = datetime(2026, 12, 28, tzinfo=UTC)
LONG = "palavra " * 400  # about 1,000 tokens


class Writer:
    """Writes this digest."""

    def __init__(self, reply: str | Callable[[LLMRequest], str]) -> None:
        self._reply = reply
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        text = self._reply if isinstance(self._reply, str) else self._reply(request)
        return LLMResponse(text, "fake", 1)

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        raise AssertionError("not streamed")


def exchange(n: int, text: str = LONG, *cited: Moment) -> Exchange:
    sources = tuple(
        SavedSource(i, m.meeting_id, "t", MeetingState.SEARCHABLE, "x", start_ms=m.start_ms)
        for i, m in enumerate(cited, 1)
    )
    return Exchange(f"e{n}", f"question {n}", NOW, text=text, sources=sources)


def talk(*exchanges: Exchange) -> Conversation:
    return Conversation("c", exchanges)


def prompt(ask: Ask) -> str:
    return prompts.context(ask, NOW, None)


def test_every_message_goes_along_whole() -> None:
    conversation = talk(*(exchange(n, f"answer {n} " + "x" * 1600 + " end") for n in range(8)))
    said = prompt(with_memory("and now?", conversation))
    assert all(f"User: question {n}\n" in said for n in range(8))
    assert said.count(" end\n") == 8
    assert "missing" not in said


def test_a_question_without_an_answer_is_left_out() -> None:
    ask = with_memory("?", talk(exchange(1, ""), exchange(2, "yes")))
    assert [t.text for t in ask.history] == ["question 2", "yes"]


def test_a_first_question_says_nothing_of_a_conversation() -> None:
    assert "Earlier" not in prompt(with_memory("?", talk()))


def test_a_short_conversation_is_not_compacted() -> None:
    writer = Writer("notes")
    assert compact(writer, talk(*(exchange(n, "yes") for n in range(20)))) is None
    # Long, but only in what stays whole.
    assert compact(writer, talk(*(exchange(n, LONG * 3) for n in range(KEPT)))) is None
    # And with too little before that to be worth a call.
    recent = [exchange(n, LONG * 3) for n in range(1, 1 + KEPT)]
    assert compact(writer, talk(exchange(0), *recent)) is None
    assert writer.requests == []


def test_compacts_past_the_limit_and_not_before() -> None:
    size = tokens(prompt(with_memory("?", talk(exchange(0))))) - tokens(
        prompt(with_memory("?", talk()))
    )
    fit = LIMIT_TOKENS // size
    assert compact(Writer("notes"), talk(*(exchange(n) for n in range(fit)))) is None
    assert compact(Writer("notes"), talk(*(exchange(n) for n in range(fit + 2)))) is not None


def test_compacts_the_older_exchanges_and_keeps_their_sources() -> None:
    pilot, vacation = Moment("2026-10-20 1:1", 65_000), Moment("2026-10-27 daily")
    first = exchange(0, f"The pilot is on Tuesday [1]. {LONG}", pilot)
    second = exchange(1, f"Bruno is away [1], the pilot stays [2]. {LONG}", vacation, pilot)
    conversation = talk(first, second, *(exchange(n) for n in range(2, 8)))
    # [2] is the daily, and nothing is [9].
    writer = Writer("- Bruno is away [2][9]\n- Pilot on Tuesday [1]")
    compacted = compact(writer, conversation, limit=6_000)
    assert compacted == Compacted(
        "e4", Digest("- Bruno is away [1]\n- Pilot on Tuesday [2]", (vacation, pilot))
    )
    asked = writer.requests[0].prompt
    assert "Bruno is away [2], the pilot stays [1]." in asked
    assert "[1] 2026-10-20 1:1 at 00:01:05\n[2] 2026-10-27 daily" in asked
    assert "question 4" in asked and "question 5" not in asked

    said = prompt(with_memory("?", replace(conversation, compacted=compacted)))
    assert "Bruno is away (2026-10-27 daily)" in said
    assert "Pilot on Tuesday (2026-10-20 1:1 at 00:01:05)" in said
    assert "question 4" not in said
    assert all(f"question {n}" in said for n in (5, 6, 7))


def test_a_digest_goes_into_the_next_one() -> None:
    old = Digest("Pilot on Tuesday [1]", (Moment("pilot", 1000),))
    exchanges = [
        exchange(0),
        *(exchange(n, f"{n} [1] {LONG}", Moment("m", n)) for n in range(1, 9)),
    ]
    writer = Writer("Pilot [1], five [6]")
    conversation = replace(talk(*exchanges), compacted=Compacted("e0", old))
    compacted = compact(writer, conversation, limit=6_000)
    asked = writer.requests[0].prompt
    assert "# Notes from before\nPilot on Tuesday [1]" in asked
    assert "question 0" not in asked
    assert compacted is not None and compacted.through == "e5"
    assert compacted.digest.sources == (Moment("pilot", 1000), Moment("m", 5))


def test_an_unusable_digest_is_not_used() -> None:
    conversation = talk(*(exchange(n) for n in range(8)))
    assert compact(Writer("  "), conversation, limit=6_000) is None
    assert compact(Writer(LONG * 10), conversation, limit=6_000) is None


def test_when_nothing_was_compacted_the_newest_that_fit_go_along() -> None:
    ask = with_memory("?", talk(*(exchange(n) for n in range(40))))
    assert ask.left_out
    assert ask.history[-2].text == "question 39"
    assert LIMIT_TOKENS < tokens(prompt(ask)) < MOST_TOKENS + 1000
    assert "missing" in prompt(ask)
    numbers = [int(n) for n in re.findall(r"question (\d+)", prompt(ask))]
    assert numbers == list(range(numbers[0], 40))


def test_the_last_exchange_goes_along_whatever_its_size() -> None:
    ask = with_memory("?", talk(exchange(1), exchange(2, LONG * 20)))
    assert [t.text for t in ask.history][0] == "question 2"
    assert ask.left_out


def test_a_digest_of_an_exchange_that_is_gone_is_not_used() -> None:
    conversation = replace(talk(exchange(1, "yes")), compacted=Compacted("gone", Digest("old")))
    ask = with_memory("?", conversation)
    assert ask.digest is None
    assert len(ask.history) == 2


def test_a_very_long_conversation_is_compacted_a_part_at_a_time() -> None:
    writer = Writer("notes")
    conversation = talk(*(exchange(n) for n in range(80)))
    first = compact(writer, conversation)
    assert first is not None and tokens(writer.requests[0].prompt) <= READ_TOKENS
    second = compact(writer, replace(conversation, compacted=first))
    assert second is not None
    assert int(first.through[1:]) < int(second.through[1:]) <= 76
