import json
from datetime import date

import pytest

from conftest import sample_draft, sample_draft_json
from minutes.domain.script import MeetingKind
from minutes.fixtures.cases import CASES, Case, case_by_id
from minutes.fixtures.generator import GenerationFailed, ScriptGenerator, build_prompt
from minutes.ports.llm import LLMRequest, LLMResponse

CASE = Case(
    id="sample-pt",
    kind=MeetingKind.ONE_ON_ONE,
    language="pt",
    on=date(2026, 11, 16),
    participants=2,
    turns=(3, 10),
    min_decisions=1,
    min_action_items=1,
    min_overlaps=1,
    brief="Uma conversa rápida sobre a data de lançamento.",
)


class FakeLLM:
    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.requests: list[LLMRequest] = []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return LLMResponse(text=self.answers.pop(0), model="fake", latency_ms=0)


def test_valid_answer_is_accepted_first_time() -> None:
    llm = FakeLLM(sample_draft_json())
    script = ScriptGenerator(llm).generate(CASE)
    assert (script.id, script.language, script.date) == ("sample-pt", "pt", date(2026, 11, 16))
    assert len(llm.requests) == 1
    assert llm.requests[0].json_schema is not None
    assert llm.requests[0].system


def test_problems_are_sent_back_and_fixed() -> None:
    bad = sample_draft()
    bad["decisions"][0]["quote"] = "vamos adiar o lançamento"
    llm = FakeLLM("not json", json.dumps(bad), sample_draft_json())
    ScriptGenerator(llm).generate(CASE)
    assert "does not match the schema" in llm.requests[1].prompt
    assert "vamos adiar o lançamento" in llm.requests[2].prompt  # previous answer quoted
    assert "is not in the text of turn t3" in llm.requests[2].prompt


def test_case_requirements_are_checked() -> None:
    case = Case(
        id=CASE.id,
        kind=CASE.kind,
        language=CASE.language,
        on=CASE.on,
        participants=3,
        turns=(10, 20),
        min_decisions=2,
        min_action_items=2,
        min_overlaps=2,
        brief=CASE.brief,
    )
    with pytest.raises(GenerationFailed) as e:
        ScriptGenerator(FakeLLM(*[sample_draft_json()] * 2), max_attempts=2).generate(case)
    message = str(e.value)
    assert "after 2 attempts" in message
    for expected in (
        "exactly 3 participants",
        "10 to 20 turns",
        "at least 2 decisions",
        "at least 2 action items",
        "at least 2 turns must overlap",
    ):
        assert expected in message


def test_prompt_names_language_date_and_counts() -> None:
    prompt = build_prompt(case_by_id("crosstalk-pt"))
    assert "Brazilian Portuguese" in prompt
    assert "2026-11-20 (Friday)" in prompt
    assert "overlaps_previous" in prompt


def test_catalogue_covers_the_required_cases() -> None:
    assert len({c.id for c in CASES}) == len(CASES)
    assert set(MeetingKind) <= {c.kind for c in CASES}
    assert {"pt", "en"} == {c.language for c in CASES}
    assert any(c.participants >= 4 for c in CASES)
    with pytest.raises(KeyError):
        case_by_id("nope")
