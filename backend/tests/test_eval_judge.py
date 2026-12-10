import json

import pytest

from minutes.domain.script import MeetingScript
from minutes.evals.judge import JudgeError, LLMJudge, SummaryItem, build_prompt, parse_answer
from minutes.ports.llm import LLMRequest, LLMResponse


class FakeLLM:
    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return LLMResponse(text=self.answers.pop(0), model="judge-model", latency_ms=0)


def answer(decisions: list[tuple[str, list[str]]], actions: list[tuple[str, list[str]]]) -> str:
    return json.dumps(
        {
            "decisions": [{"text": t, "matches": m} for t, m in decisions],
            "action_items": [{"text": t, "matches": m} for t, m in actions],
        }
    )


def test_prompt_lists_ground_truth_with_ids_and_marks_you(script: MeetingScript) -> None:
    prompt = build_prompt(script, "# Resumo")
    assert "- D1: O app será lançado na sexta, 20/11." in prompt
    assert "- A1: Bruno Lima: Terminar os testes de pagamento (due 2026-11-19)" in prompt
    assert "Ana Souza, Gerente de engenharia (you)" in prompt
    assert "<summary>\n# Resumo\n</summary>" in prompt


def test_parse_answer_keeps_bullets_and_dedupes_ids(script: MeetingScript) -> None:
    judgment = parse_answer(
        answer([("Lançamento na sexta", ["D1", "D1"])], [("Bruno — testes", [])]), script
    )
    assert judgment.decisions == (SummaryItem("Lançamento na sexta", ("D1",)),)
    assert judgment.action_items == (SummaryItem("Bruno — testes", ()),)


def test_parse_answer_rejects_ids_of_the_wrong_kind(script: MeetingScript) -> None:
    with pytest.raises(ValueError, match="unknown id 'A1'"):
        parse_answer(answer([("x", ["A1"])], []), script)


def test_invalid_answer_is_retried_with_the_error(script: MeetingScript) -> None:
    llm = FakeLLM(answer([("x", ["D9"])], []), answer([("x", ["D1"])], []))
    judgment = LLMJudge(llm).judge(script, "# Resumo")
    assert judgment.judge_model == "judge-model"
    assert judgment.decisions[0].matches == ("D1",)
    assert "unknown id 'D9'" in llm.requests[1].prompt
    assert llm.requests[0].json_schema is not None


def test_gives_up_after_the_last_attempt(script: MeetingScript) -> None:
    with pytest.raises(JudgeError, match="no valid judgment after 2 attempts"):
        LLMJudge(FakeLLM("nope", "still not json")).judge(script, "# Resumo")
