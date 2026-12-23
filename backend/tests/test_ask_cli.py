import signal
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from chat_fakes import LetterEmbedder, ScriptedLLM, number_of
from minutes.cli import app
from minutes.ports.llm import LLMError

LUMEN = "2026-10-08-interview-lumen"


class ClosableEmbedder(LetterEmbedder):
    def __enter__(self) -> "ClosableEmbedder":
        return self

    def __exit__(self, *_: object) -> None:
        pass


@pytest.fixture(autouse=True)
def signals() -> Iterator[None]:
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
    yield
    for number, handler in before.items():
        signal.signal(number, handler)


def use(llm: ScriptedLLM, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("minutes.rag.chat.chat_llm", lambda _: llm)
    monkeypatch.setattr("minutes.rag.chat_cli.local_embedder", lambda _: ClosableEmbedder())


def test_ask_prints_the_answer_and_its_sources(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    llm = ScriptedLLM(
        [[{"tool": "search_passages", "text": "CTO"}]],
        lambda r: f"Three steps [{number_of(r.prompt, 'said in the meeting')}].",
    )
    use(llm, monkeypatch)
    now = "2026-10-30T18:00:00-0300"
    result = CliRunner().invoke(
        app, ["ask", str(library), "And then?", "--meeting", LUMEN, "--now", now]
    )
    assert result.exit_code == 0, result.output
    assert "Three steps [1].\n" in result.stdout
    assert "[1] Entrevista" in result.stdout and f"{LUMEN} at 00:" in result.stdout
    assert "Searching for “CTO”" in result.stderr
    assert "Now: Friday 2026-10-30 18:00" in llm.requests[0].prompt


def test_ask_says_what_is_wrong_on_the_last_line(
    library: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use(ScriptedLLM(), monkeypatch)
    for args, message in (
        ([str(library), "q", "--meeting", "nope"], "There is no meeting nope"),
        ([str(tmp_path), "q"], "run minutes index"),
        ([str(library), " "], "The question is empty"),
    ):
        result = CliRunner().invoke(app, ["ask", *args])
        assert result.exit_code == 1
        assert message in result.output.splitlines()[-1]


def test_an_error_after_some_text_has_its_own_line(
    library: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Failing(ScriptedLLM):
        def stream(self, request, on_text):  # type: ignore[no-untyped-def]
            on_text("The pilot starts")
            raise LLMError("overloaded")

    use(Failing(), monkeypatch)
    result = CliRunner().invoke(app, ["ask", str(library), "When?"])
    assert result.exit_code == 1
    assert result.stdout == "The pilot starts\noverloaded\n"
