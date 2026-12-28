"""`minutes serve`'s server, over a real socket."""

import http.client
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from chat_fakes import LetterEmbedder
from minutes.adapters.chats_folder import ChatsFolder
from minutes.api import Chat, Work, run_server
from minutes.domain.chat import Answer, ChatEvent, Outcome, Question, Step, TextPiece
from minutes.ports.llm import LLMCancelled, LLMError, LLMProvider
from minutes.rag.chat import answerer
from minutes.rag.conversations import Conversations

CONVERSATION = "0B8F6A52-6B0B-4C0E-9B5E-0D3B5E1F7A10"
EXCHANGE = "5B0D2C1E-32F5-4B8E-A2B3-8F6B1C9D0E01"
ASK = {"conversation_id": CONVERSATION, "exchange_id": EXCHANGE, "question": "q"}

Answering = Callable[[Question, threading.Event], Iterator[ChatEvent]]
Compacting = Callable[[str, threading.Event], None]


class FakeChat:
    def __init__(self, ask: Answering, compact: Compacting = lambda *_: None) -> None:
        self.ask, self.compact = ask, compact


class Client:
    def __init__(self, port: int, token: str) -> None:
        self.port, self.token = port, token

    def open(
        self, body: object, token: str | None = None
    ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request(
            "POST",
            "/ask",
            json.dumps(body),
            {
                "Authorization": f"Bearer {token or self.token}",
                "Content-Type": "application/json",
            },
        )
        return connection, connection.getresponse()

    def ask(self, body: object, token: str | None = None) -> tuple[int, list[dict[str, object]]]:
        connection, response = self.open(body, token)
        try:
            text = response.read().decode()
            return response.status, [json.loads(line) for line in text.splitlines()]
        finally:
            connection.close()


Serve = Callable[..., tuple[Client, threading.Thread]]


@pytest.fixture
def serve(capfd: pytest.CaptureFixture[str]) -> Iterator[Serve]:
    threads = []

    def start(chat: Chat, idle_s: float = 1.0) -> tuple[Client, threading.Thread]:
        thread = threading.Thread(target=run_server, args=(chat, idle_s))
        thread.start()
        threads.append(thread)
        deadline, output = time.monotonic() + 10, ""
        while time.monotonic() < deadline:
            output += capfd.readouterr().out
            ready = re.search(r"^READY (\{.*\})$", output, re.M)
            if ready:
                return Client(**json.loads(ready[1])), thread
            time.sleep(0.02)
        raise AssertionError("not ready")

    yield start
    for thread in threads:
        thread.join(15)  # idle: each server ends by itself
        assert not thread.is_alive()


def test_streams_the_steps_the_text_and_the_answer(serve: Serve) -> None:
    asked: list[Question] = []
    go_on = threading.Event()

    def answer(ask: Question, _: threading.Event) -> Iterator[ChatEvent]:
        asked.append(ask)
        yield Step("list_meetings", "Looking")
        assert go_on.wait(10)  # only once the client has read the step: it is not held back
        yield TextPiece("Três")
        yield Answer("Três", Outcome.ANSWERED, ())

    client, _ = serve(FakeChat(answer))
    connection, response = client.open({**ASK, "meeting_id": "m", "replaces": [CONVERSATION]})
    assert json.loads(response.readline())["label"] == "Looking"
    go_on.set()
    rest = [json.loads(line) for line in response.read().decode().splitlines()]
    connection.close()
    assert rest == [
        {"type": "text", "text": "Três"},
        {"type": "answer", "outcome": "answered", "text": "Três", "sources": []},
    ]
    assert asked == [Question(CONVERSATION, EXCHANGE, "q", "m", frozenset({CONVERSATION}))]


def test_needs_the_token_and_a_question(serve: Serve) -> None:
    def answer(*_: object) -> Iterator[ChatEvent]:
        raise AssertionError("it must not run")

    client, _ = serve(FakeChat(answer))
    assert client.ask(ASK, token="wrong")[0] == 401
    assert client.ask({**ASK, "question": ""})[0] == 422
    assert client.ask({**ASK, "history": []})[0] == 422
    assert client.ask({**ASK, "conversation_id": "../../x"})[0] == 422


def test_an_error_is_the_last_line(serve: Serve) -> None:
    errors: list[Exception] = [LLMError("not signed in"), RuntimeError("/private/path")]

    def answer(*_: object) -> Iterator[ChatEvent]:
        yield Step("list_meetings", "Looking")
        raise errors.pop(0)

    client, _ = serve(FakeChat(answer))
    assert client.ask(ASK)[1][-1] == {
        "type": "error",
        "message": "not signed in",
        "no_index": False,
    }
    assert "private" not in str(client.ask(ASK)[1][-1])


def test_a_folder_without_an_index_says_what_to_run(serve: Serve, tmp_path: Path) -> None:
    class NoLLM:
        complete = stream = None

    llm: LLMProvider = NoLLM()  # type: ignore[assignment]
    chat = Conversations(ChatsFolder(tmp_path), answerer(tmp_path, LetterEmbedder(), llm), llm)
    client, _ = serve(chat)
    error = client.ask(ASK)[1][-1]
    assert "run minutes index" in str(error["message"])
    assert error["no_index"] is True


def test_a_client_that_leaves_cancels_the_answer(serve: Serve) -> None:
    cancelled = threading.Event()

    def answer(_: Question, cancel: threading.Event) -> Iterator[ChatEvent]:
        yield Step("list_meetings", "Looking")
        if cancel.wait(10):
            cancelled.set()
        raise LLMCancelled("cancelled")

    client, _ = serve(FakeChat(answer))
    connection, response = client.open(ASK)
    response.readline()
    response.close()
    connection.close()
    assert cancelled.wait(5)


def test_does_not_stop_while_it_answers(serve: Serve) -> None:
    def answer(*_: object) -> Iterator[ChatEvent]:
        time.sleep(2.5)
        yield TextPiece("late")

    client, thread = serve(FakeChat(answer), idle_s=1.0)
    assert client.ask(ASK)[1] == [{"type": "text", "text": "late"}]
    thread.join(10)
    assert not thread.is_alive()


def test_compacts_after_the_answer_and_before_it_goes_idle(serve: Serve) -> None:
    answered, compacted = threading.Event(), threading.Event()

    def answer(*_: object) -> Iterator[ChatEvent]:
        yield Answer("Yes", Outcome.ANSWERED, ())

    def compact(conversation: str, cancel: threading.Event) -> None:
        assert conversation == CONVERSATION
        assert answered.wait(10)  # the client got its answer without waiting for this
        assert not cancel.wait(2)  # longer than the server stays without work
        compacted.set()

    client, _ = serve(FakeChat(answer, compact), idle_s=1.0)
    assert client.ask(ASK)[1][-1]["text"] == "Yes"
    answered.set()
    assert compacted.wait(10)


def test_an_answer_that_did_not_end_is_not_compacted(serve: Serve) -> None:
    def answer(*_: object) -> Iterator[ChatEvent]:
        yield TextPiece("Ye")
        raise LLMError("cut")

    compacted: list[str] = []
    client, thread = serve(FakeChat(answer, lambda conversation, _: compacted.append(conversation)))
    client.ask(ASK)
    thread.join(10)
    assert not thread.is_alive()
    assert compacted == []


def test_stopping_cancels_what_is_running_and_what_starts_later() -> None:
    work = Work()
    running = work.start()
    assert work.idle_s() == 0
    work.stop()
    assert running.is_set()
    assert work.start().is_set()
