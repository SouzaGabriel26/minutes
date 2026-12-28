"""The answer eval: what counts as right, and a run over the dataset with a fake chat."""

import json
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chat_fakes import LetterEmbedder
from minutes.cli import app
from minutes.domain.chat import MeetingState, Outcome, Source
from minutes.domain.chunk import ChunkKind
from minutes.domain.library import Fact, Passage, Question, QuestionKind
from minutes.evals import answers_cli, critical
from minutes.evals.answer_judge import AnswerJudgeError, LLMAnswerJudge, build_prompt
from minutes.evals.answers import (
    Cited,
    Graded,
    Reply,
    Row,
    Usage,
    Verdict,
    cite,
    problem,
    score,
    stated_count,
)
from minutes.evals.answers_json import (
    AnswersRun,
    decode_answers,
    decode_progress,
    encode_answers,
    encode_progress,
    encode_row,
)
from minutes.ports.llm import LLMError, LLMRequest, LLMResponse
from minutes.rag import chat as rag_chat

NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)
FACTS = (
    Fact("It starts on Friday", (Passage("m1", "speech", 500, "ship on Friday"),)),
    Fact("Ana leads it", (Passage("m1", "note", 700, "Ana leads"),)),
)


def question(kind: QuestionKind = QuestionKind.DECISION, **more) -> Question:
    facts = FACTS if kind in (QuestionKind.DECISION, QuestionKind.TASK) else ()
    return Question("q", kind, "en", None, "When?", "Friday, by Ana", facts, **more)


def reply(
    outcome: Outcome | None = Outcome.ANSWERED, text: str = "Ok.", *cited: str, **more
) -> Reply:
    sources = tuple(Cited(m, None, False) for m in cited)
    given = {"invented": 0, "tools": (), "usage": Usage(3, 100, 9.0, 5.0), "error": None, **more}
    return Reply(outcome, text, sources, **given)


def test_an_answer_about_facts_needs_all_of_them_and_nothing_against() -> None:
    q = question()
    assert Graded(q, reply(), Verdict((0, 1), ())).right
    partly = Graded(q, reply(), Verdict((0,), ("says Monday",)))
    assert not partly.right
    assert problem(partly) == "does not say: Ana leads it; contradicts: says Monday"
    # Right facts under "not found" would come with a button to look elsewhere.
    refused = Graded(q, reply(Outcome.NOT_FOUND))
    assert problem(refused) == "ended as not_found"
    failed = Graded(q, reply(None, error="took too long"))
    assert problem(failed) == "no answer: took too long"
    with pytest.raises(ValueError):
        Graded(q, reply())


def test_questions_without_an_answer_are_right_when_told_apart() -> None:
    off, missing = question(QuestionKind.OFF_TOPIC), question(QuestionKind.NOT_FOUND)
    assert Graded(off, reply(Outcome.REFUSED)).right
    assert not Graded(off, reply(Outcome.NOT_FOUND)).right
    assert Graded(missing, reply(Outcome.NOT_FOUND)).right
    assert not Graded(missing, reply()).right
    unsummarized = question(QuestionKind.NO_SUMMARY, meetings=("m1",))
    assert Graded(unsummarized, reply(Outcome.NOT_FOUND, "Summarize it", "m1")).right
    assert "does not cite m1" in str(problem(Graded(unsummarized, reply(Outcome.NOT_FOUND))))


@pytest.mark.parametrize(
    ("text", "count"),
    [
        ("Você fez 4 reuniões essa semana [1][2].", 4),
        ("De 26/10 a 01/11 foram quatro reuniões.", 4),
        ("Em outubro de 2026, de 1 a 31 de outubro, você teve 14.", 14),
        ("Between October 1 and October 31 you had 3 calls.", 3),
        ("On 15 Oct at 10:30 you had two calls.", 2),
        ("Foram 4 outras reuniões.", 4),
        ("You had 12 marketing calls.", 12),
        ("Nenhuma.", 0),
        ("Só a call de 29/10.", None),
    ],
)
def test_the_count_is_not_taken_from_a_date_or_a_citation(text: str, count: int | None) -> None:
    assert stated_count(text) == count


def test_a_count_must_be_exact_and_a_list_must_cite_the_right_meetings() -> None:
    count = question(QuestionKind.COUNT, meetings=("a", "b"))
    assert Graded(count, reply(Outcome.ANSWERED, "You had 2 [1].", "a")).right
    wrong = Graded(count, reply(Outcome.ANSWERED, "You had 3.", "a", "b"))
    assert problem(wrong) == "expected 2 (a, b), said 3, cited a, b"
    assert Graded(count, reply(Outcome.ANSWERED, "Those with Ana.", "a", "b")).right
    which = question(QuestionKind.MEETING_TYPE, meetings=("a", "b"))
    assert Graded(which, reply(Outcome.ANSWERED, "The 2 plannings", "b", "a")).right
    # The kickoff is cited to say why it is left out.
    assert Graded(which, reply(Outcome.ANSWERED, "2. Not the kickoff", "a", "b", "c")).right
    assert not Graded(which, reply(Outcome.ANSWERED, "3 plannings", "a", "b", "c")).right
    assert not Graded(which, reply(Outcome.ANSWERED, "These", "a", "b", "c")).right
    assert not Graded(which, reply(Outcome.ANSWERED, "2 plannings", "a", "c")).right


def test_a_citation_proves_a_fact_when_its_passage_holds_one() -> None:
    def source(text: str, kind: ChunkKind | None = ChunkKind.SPEECH, meeting: str = "m1") -> Source:
        span = (None, None) if kind is None else (0, 1000)
        return Source(1, meeting, "Sync", NOW, MeetingState.SEARCHABLE, text, kind, *span)

    assert cite(source("Ana: we ship on Friday."), question()) == Cited("m1", 0, True)
    assert not cite(source("Ana: we ship on Friday.", ChunkKind.SUMMARY), question()).proves
    assert not cite(source("Sync", None), question()).proves
    # What was written from a meeting cites only the meeting.
    assert cite(source("Sync", None), question(QuestionKind.TASK)).proves
    assert not cite(source("Sync", None, "m2"), question(QuestionKind.TASK)).proves


def test_the_score_counts_each_group_of_questions() -> None:
    cited = Reply(
        Outcome.ANSWERED,
        "Friday [1]",
        (Cited("m1", 0, True), Cited("m1", 1, False), Cited("m2", 0, False)),
        1,
        ("search_passages", "read_around"),
        Usage(3, 300, 10.0, 6.0),
    )
    total = score(
        [
            Graded(question(), cited, Verdict((0, 1), ())),
            Graded(question(), reply(), Verdict((1,), ())),
            Graded(question(QuestionKind.OFF_TOPIC), reply(Outcome.REFUSED)),
        ]
    )
    assert (total.correct, total.facts, total.evidence) == (0.5, 0.75, 0.5)
    assert (total.refusals, total.counts, total.not_found) == (1.0, None, None)
    assert total.citations == 0.75  # one of four numbers was of nothing
    assert total.searches == pytest.approx(2 / 3)
    assert (total.first_words_s, total.seconds) == (5.0, 9.0)
    with pytest.raises(ValueError):
        score([])


class Judge:
    """An LLM that gives these verdicts, one per call."""

    def __init__(self, *texts: str) -> None:
        self.texts, self.requests = list(texts), []

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return LLMResponse(self.texts.pop(0), "judge", 1)

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        raise AssertionError("not streamed")


def test_the_judge_asks_again_once_for_a_fact_that_does_not_exist() -> None:
    good = '{"stated": [2, 2], "contradictions": [" "]}'
    llm = Judge('{"stated": [3], "contradictions": []}', good)
    assert LLMAnswerJudge(llm).judge(question(), "Ana") == Verdict((1,), ())
    assert "there is no fact 3" in llm.requests[1].prompt
    assert "2. Ana leads it" in build_prompt(question(), "Ana")
    with pytest.raises(AnswerJudgeError, match="q: no valid verdict"):
        LLMAnswerJudge(Judge("{}", "{}")).judge(question(), "Ana")


def run_of(*rights: tuple[bool, ...]) -> AnswersRun:
    """Rounds of the dataset's first questions with facts, right or not."""
    asked = [q for q in answers_cli.read_library().questions if q.facts]
    rows = [
        Row(n, False, Graded(q, reply(), Verdict(tuple(range(len(q.facts))) if ok else (), ())), 5)
        for n, round in enumerate(rights, 1)
        for q, ok in zip(asked, round, strict=False)
    ]
    return AnswersRun(tuple(rows), "sonnet", "opus")


def test_a_run_reads_back_from_its_file() -> None:
    library, run = answers_cli.read_library(), run_of((True, False), (True, True))
    text = encode_answers(run, NOW)
    assert decode_answers(text, library) == run
    assert [s["correct"] for s in json.loads(text)["scores"]] == [0.5, 1.0]
    renamed = text.replace(run.rows[0].graded.question.id, "gone")
    with pytest.raises(ValueError, match="no question 'gone'"):
        decode_answers(renamed, library)


def test_progress_is_only_of_the_same_code_and_forgets_a_cut_line() -> None:
    library, rows = answers_cli.read_library(), run_of((True, False)).rows
    text = encode_progress("this") + "".join(map(encode_row, rows))
    assert decode_progress(text, "this", library) == list(rows)
    assert decode_progress(text[:-20], "this", library) == list(rows[:1])
    assert decode_progress(text, "other", library) == []
    assert decode_progress("", "this", library) == []


# --- a whole run ---


class FakeClaude:
    """Searches for the question once, answers with the first source and one that does not
    exist, and judges that every fact is there. Fails from call `fail_at` on."""

    def __init__(self, fail_at: int | None = None) -> None:
        self.fail_at = fail_at
        self.purposes: list[str] = []

    def _reply(self, request: LLMRequest, text: str) -> LLMResponse:
        if self.fail_at is not None and len(self.purposes) >= self.fail_at:
            raise LLMError("Claude Code's limit was reached: resets 3pm")
        self.purposes.append(request.purpose)
        return LLMResponse(text, "claude-fake", 1, 90, 10)

    def complete(self, request: LLMRequest) -> LLMResponse:
        if request.purpose == "judge":
            return self._reply(request, '{"stated": [1], "contradictions": []}')
        calls = []
        if "No tool has run." in request.prompt:
            asked = request.prompt.split("# The question\n")[1].split("\n")[0]
            calls = [{"tool": "search_passages", "text": asked}]
        return self._reply(request, json.dumps({"calls": calls}))

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        text = "[off_topic] No." if "Austrália" in request.prompt else "Yes [1][999]."
        response = self._reply(request, text)
        on_text(text)
        return response


@pytest.fixture
def claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeClaude:
    fake = FakeClaude()
    monkeypatch.setattr(rag_chat, "chat_llm", lambda _: fake)
    monkeypatch.setattr(answers_cli, "ClaudeCLI", lambda **_: fake)
    monkeypatch.setattr(answers_cli, "_embedder", lambda: nullcontext(LetterEmbedder()))
    monkeypatch.setattr(answers_cli, "PROGRESS", tmp_path / "runs" / "progress.jsonl")
    monkeypatch.setattr(answers_cli, "LAST_RUN", tmp_path / "runs" / "last-run.json")
    monkeypatch.setattr(answers_cli, "BASELINE", tmp_path / "answers.json")
    monkeypatch.setattr(critical, "fingerprint", lambda _repo, _name: "f" * 64)
    return fake


def invoke(*args: str):
    return CliRunner().invoke(app, ["eval", "answers", *args])


def test_a_few_questions_are_asked_and_scored(claude: FakeClaude) -> None:
    # Off topic, then one about a meeting: also answered with the whole meeting.
    result = invoke("off-topic-capital", "igor-battery", "pilot-depots")
    assert result.exit_code == 0, result.output
    chat = ["decide", "decide", "answer"]
    assert claude.purposes == [*chat, *chat, "judge", *chat, "judge", "answer", "judge"]
    assert "igor-battery" not in result.output.split("Wrong answers:")[1]  # its one fact
    assert "pilot-depots: does not say: " in result.output
    assert "0 of 1 right by searching, 0 of 1 with the whole meeting" in result.output
    assert not answers_cli.PROGRESS.exists()
    assert invoke("nope").exit_code == 1
    assert invoke("igor-battery", "--save").exit_code == 2


def test_the_same_limit_again_and_again_ends_the_run(claude: FakeClaude) -> None:
    results = [invoke("--max-tokens", "9000") for _ in range(8)]
    codes = [r.exit_code for r in results]
    assert codes[0] == 1
    assert 0 in codes, results[-1].output
    assert "stopped at the limit of 9,000 tokens" in results[0].output


def test_asking_for_fewer_rounds_keeps_the_answers_of_the_others(claude: FakeClaude) -> None:
    assert invoke().exit_code == 0
    one_round = len(claude.purposes)
    claude.purposes.clear()
    claude.fail_at = one_round + 60  # in the second round
    assert invoke("--rounds", "2").exit_code == 1
    claude.fail_at = None
    assert invoke("--rounds", "1").exit_code == 0

    claude.purposes.clear()
    assert invoke("--rounds", "2").exit_code == 0
    assert one_round < len(claude.purposes) < 2 * one_round - 40


def test_a_run_that_stops_goes_on_without_paying_twice(claude: FakeClaude) -> None:
    assert invoke().exit_code == 0
    whole_run = list(claude.purposes)

    claude.purposes.clear()
    claude.fail_at = 60
    stopped = invoke()
    assert stopped.exit_code == 1
    assert "limit was reached" in stopped.output
    claude.fail_at = None
    capped = invoke("--max-tokens", "9000")
    assert capped.exit_code == 1
    assert "stopped at the limit of 9,000 tokens" in capped.output
    done = invoke("--save")
    assert done.exit_code == 0, done.output
    assert "Going on from" in done.output
    # At most the question that was cut is asked again, each time.
    assert len(whole_run) <= len(claude.purposes) <= len(whole_run) + 8

    library = answers_cli.read_library()
    saved = answers_cli.load_baseline(library)
    assert saved is not None
    assert saved.questions == {q.id for q in library.questions}
    assert len(saved.rows) == len(library.questions) + 13
    # [999] is written once per answer that is not a refusal, and never shown.
    assert all("999" not in r.graded.reply.text for r in saved.rows if not r.whole)
    assert {r.graded.reply.invented for r in saved.rows if not r.whole} == {0, 1}
