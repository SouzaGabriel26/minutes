"""The long-conversation eval, over the committed dataset and baseline, with a fake LLM."""

import json
from collections.abc import Callable
from contextlib import nullcontext

import pytest

from chat_fakes import LetterEmbedder
from minutes.evals.answers import OverBudget
from minutes.evals.answers_cli import load_baseline, read_library
from minutes.evals.memory import (
    CUT,
    DIGEST,
    FOLLOW_UPS,
    conversation_of,
    cut,
    decode_follow_ups,
    report_lines,
    run_memory,
)
from minutes.ports.llm import LLMRequest, LLMResponse

FOLLOW = decode_follow_ups(FOLLOW_UPS.read_text(encoding="utf-8"))


class FakeClaude:
    """Knows a thing when the notes on the start of the conversation are in the prompt."""

    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if request.purpose == "compact":
            text = "THE-START [1]"
        elif request.purpose == "judge":
            asked = request.prompt.split("# The expected facts\n")[1].split("\n\n")[0]
            facts = [int(line.split(".")[0]) for line in asked.splitlines()]
            stated = facts if "I know" in request.prompt else []
            text = json.dumps({"stated": stated, "contradictions": []})
        else:
            text = '{"calls": []}'
        return LLMResponse(text, "fake", 1, 100, 10)

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        self.requests.append(request)
        text = "I know" if "THE-START" in request.prompt else "No idea"
        on_text(text)
        return LLMResponse(text, "fake", 1, 100, 10)


def run(llm: FakeClaude, max_tokens: int = 10**6):
    library = read_library()
    baseline = load_baseline(library)
    assert baseline is not None
    rows: list[dict[str, object]] = []
    search = nullcontext(LetterEmbedder())
    results, used = run_memory(
        library, baseline, FOLLOW, 1, llm, llm, search, max_tokens, rows.append
    )
    return results, used, rows


def test_asks_each_question_with_the_digest_and_with_the_old_cut() -> None:
    llm = FakeClaude()
    results, used, rows = run(llm)
    assert len(results) == 2 * len(FOLLOW[1])
    assert all(r.right == (r.way == DIGEST) for r in results)
    assert {r.way for r in results} == {DIGEST, CUT}
    assert used == 110 * len(llm.requests)
    assert rows[0]["digest"] == "THE-START [1]"  # really compacted, at the eval's limit
    lines = report_lines(results)
    assert "10 of 10" in lines[1] and "0 of 10" in lines[2]
    assert len([line for line in lines if line.startswith("  ")]) >= 10


def test_the_old_cut_does_not_reach_the_start() -> None:
    library = read_library()
    baseline = load_baseline(library)
    assert baseline is not None
    conversation = conversation_of(baseline, library, FOLLOW[0])
    assert [e.id for e in conversation.exchanges][: len(FOLLOW[0])] == FOLLOW[0]
    ask = cut("?", conversation)
    assert len(ask.history) == 8
    beginning = {e.question for e in conversation.exchanges[: len(FOLLOW[0])]}
    assert not beginning & {t.text for t in ask.history}


def test_stops_at_the_limit() -> None:
    with pytest.raises(OverBudget):
        run(FakeClaude(), 1000)
