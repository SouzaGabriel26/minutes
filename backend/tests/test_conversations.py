"""Asking in a saved conversation."""

import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from chat_fakes import ScriptedLLM, tools
from minutes.adapters.chats_folder import CHATS_NAME, ChatsFolder
from minutes.adapters.sqlite_index import SqliteIndex
from minutes.domain.chat import (
    Answer,
    Ask,
    ChatEvent,
    MeetingState,
    Outcome,
    Question,
    Source,
    Spent,
    Step,
    TextPiece,
)
from minutes.domain.conversation import Conversation, Status
from minutes.ports.conversations import ConversationError
from minutes.ports.llm import LLMCancelled, LLMError, LLMRequest, LLMResponse
from minutes.ports.search_index import IndexNotMadeError
from minutes.rag.agent import AgentError, answer_question
from minutes.rag.conversations import Conversations
from minutes.rag.memory import LIMIT_TOKENS

NOW = datetime(2026, 12, 28, 20, tzinfo=UTC)
SOURCE = Source(1, "m", "Title", NOW, MeetingState.SEARCHABLE, "said", None, 5, 9)


class Agent:
    def __init__(self) -> None:
        self.asked: list[Ask] = []
        self.text = "Yes [1]."
        self.fails: Exception | None = None
        self.meanwhile: Callable[[], object] = lambda: None

    def __call__(self, ask: Ask, _: threading.Event) -> Iterator[ChatEvent]:
        self.asked.append(ask)
        yield Spent(100)
        yield Step("list_meetings", "Looking")
        yield TextPiece(self.text)
        self.meanwhile()
        if self.fails:
            raise self.fails
        yield Answer(self.text, Outcome.ANSWERED, (SOURCE,))


class Writer:
    def __init__(self) -> None:
        self.calls = 0
        self.meanwhile: Callable[[], object] = lambda: None
        self.fails: Exception | None = None

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        self.meanwhile()
        if self.fails:
            raise self.fails
        return LLMResponse("notes [1]", "fake", 1, 30, 5)

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        raise AssertionError("not streamed")


class Chat:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.store = ChatsFolder(folder)
        self.agent, self.writer = Agent(), Writer()
        self.conversations = Conversations(self.store, self.agent, self.writer, lambda: NOW)

    def ask(self, exchange: str, *replaces: str, meeting: str | None = None) -> list[ChatEvent]:
        question = Question("c", exchange, f"question {exchange}", meeting, frozenset(replaces))
        return list(self.conversations.ask(question, threading.Event()))

    def saved(self) -> Conversation:
        conversation = self.store.load("c")
        assert conversation is not None
        return conversation

    def ids(self) -> list[str]:
        return [e.id for e in self.saved().exchanges]

    def delete(self) -> None:
        (self.folder / CHATS_NAME / "c.json").unlink()


@pytest.fixture
def chat(tmp_path: Path) -> Chat:
    return Chat(tmp_path)


def test_saves_the_question_then_the_answer(chat: Chat) -> None:
    def while_answering() -> None:
        assert chat.saved().exchanges[0].status is Status.ANSWERING

    chat.agent.meanwhile = while_answering
    assert isinstance(chat.ask("a")[-1], Answer)
    saved = chat.saved().exchanges[0]
    assert (saved.status, saved.text, saved.steps) == (Status.DONE, "Yes [1].", ("Looking",))
    assert (saved.question, saved.asked_at, saved.outcome) == ("question a", NOW, "answered")
    assert saved.sources[0].start_ms == 5


def test_a_follow_up_knows_what_was_said(chat: Chat) -> None:
    chat.ask("a")
    chat.ask("b")
    assert chat.agent.asked[0].history == ()
    assert [t.text for t in chat.agent.asked[1].history] == ["question a", "Yes [1]."]
    assert chat.ids() == ["a", "b"]


def test_asking_again_takes_the_place_of_the_last_answer(chat: Chat) -> None:
    chat.ask("a")
    chat.ask("b")
    chat.ask("c", "b", "never saved")
    assert chat.ids() == ["a", "c"]
    assert len(chat.agent.asked[-1].history) == 2
    chat.ask("c")  # sent twice
    assert chat.ids() == ["a", "c"]
    chat.ask("d", "a")  # not the last one
    assert chat.ids() == ["a", "c", "d"]


def test_a_failure_is_saved_with_what_there_was(chat: Chat) -> None:
    chat.agent.fails = LLMError("not signed in")
    with pytest.raises(LLMError):
        chat.ask("a")
    saved = chat.saved().exchanges[0]
    assert (saved.status, saved.error, saved.no_index) == (Status.FAILED, "not signed in", False)
    assert saved.text == "Yes."  # its [1] would name nothing
    chat.agent.fails = IndexNotMadeError("no index")
    with pytest.raises(IndexNotMadeError):
        chat.ask("b")
    assert chat.saved().exchanges[1].no_index is True


def test_a_failure_of_the_real_agent_is_not_taken_for_a_stop(
    tmp_path: Path, library: Path, library_index: SqliteIndex
) -> None:
    def signed_out(_: LLMRequest) -> str:
        raise LLMError("not signed in")

    def answer(ask: Ask, cancel: threading.Event) -> Iterator[ChatEvent]:
        found = tools(library, library_index)
        yield from answer_question(ScriptedLLM([signed_out]), found, ask, NOW, cancel)

    chat = Chat(tmp_path)
    chat.conversations = Conversations(chat.store, answer, chat.writer, lambda: NOW)
    with pytest.raises(LLMError):
        chat.ask("a")
    saved = chat.saved().exchanges[0]
    assert (saved.status, saved.error) == (Status.FAILED, "not signed in")


def test_a_stopped_answer_is_saved_as_stopped(chat: Chat) -> None:
    chat.agent.fails = LLMCancelled("cancelled")
    with pytest.raises(LLMCancelled):
        chat.ask("a")
    assert chat.saved().exchanges[0].status is Status.STOPPED

    # `claude` was ended together with the server: not a failure.
    cancel = threading.Event()
    chat.agent.meanwhile, chat.agent.fails = cancel.set, LLMError("exit code 143")
    with pytest.raises(LLMError):
        list(chat.conversations.ask(Question("c", "b", "?"), cancel))
    assert chat.saved().exchanges[1].status is Status.STOPPED


def test_a_follow_up_waits_for_a_stopped_answer_to_be_saved(chat: Chat) -> None:
    writing, go_on = threading.Event(), threading.Event()

    def stopping() -> None:
        writing.set()
        assert go_on.wait(10)
        chat.agent.meanwhile = lambda: None

    chat.agent.meanwhile = stopping
    first = threading.Thread(target=chat.ask, args=("a",))
    first.start()
    assert writing.wait(10)
    threading.Timer(0.2, go_on.set).start()
    chat.ask("b")
    first.join(10)
    assert [t.text for t in chat.agent.asked[1].history] == ["question a", "Yes [1]."]


def test_an_answer_its_server_never_ended_reads_as_stopped(chat: Chat) -> None:
    chat.ask("a")
    conversation = chat.saved()
    cut = replace(conversation.exchanges[0], status=Status.ANSWERING, text="")
    chat.store.save(replace(conversation, exchanges=(cut,)))
    chat.ask("b")
    assert [e.status for e in chat.saved().exchanges] == [Status.STOPPED, Status.DONE]


def test_a_conversation_deleted_while_it_is_answered_stays_deleted(chat: Chat) -> None:
    chat.agent.meanwhile = chat.delete
    chat.ask("a")
    assert chat.store.load("c") is None


def test_a_question_cancelled_before_it_is_saved_starts_nothing(chat: Chat) -> None:
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(LLMCancelled):
        list(chat.conversations.ask(Question("c", "a", "?"), cancel))
    assert chat.store.load("c") is None
    assert chat.agent.asked == []


def test_a_file_that_cannot_be_read_is_left_as_it_is(chat: Chat) -> None:
    chat.ask("a")
    file = chat.folder / CHATS_NAME / "c.json"
    file.write_text("not json")
    with pytest.raises(ConversationError):
        chat.ask("b")
    assert file.read_text() == "not json"
    assert len(chat.agent.asked) == 1


def test_a_conversation_stays_in_its_meeting(chat: Chat) -> None:
    chat.ask("a", meeting="m")
    assert chat.agent.asked[0].meeting_id == "m"
    with pytest.raises(ConversationError):
        chat.ask("b")


def test_an_empty_question_is_not_saved(chat: Chat) -> None:
    with pytest.raises(AgentError):
        list(chat.conversations.ask(Question("c", "a", "  "), threading.Event()))
    assert chat.store.load("c") is None


def test_an_answer_that_cannot_be_saved_is_still_given(chat: Chat) -> None:
    (chat.folder / CHATS_NAME).write_text("a file where the folder goes")
    # Not even readable as a folder: the conversation is as good as unreadable.
    with pytest.raises(ConversationError):
        chat.ask("a")
    (chat.folder / CHATS_NAME).unlink()

    def full(_: Conversation) -> None:
        raise OSError("no space left on device")

    chat.store.save = full  # type: ignore[method-assign]
    assert isinstance(chat.ask("a")[-1], Answer)


def test_counts_what_was_spent_and_what_the_next_question_sends(chat: Chat) -> None:
    events = chat.ask("a")
    assert not any(isinstance(e, Spent) for e in events)  # not for the app's stream
    first = chat.saved().usage
    assert first is not None
    assert (first.spent_tokens, first.context_limit) == (100, LIMIT_TOKENS)
    assert first.context_tokens > 0
    chat.ask("b", "a")  # in place of the first, which was paid for all the same
    second = chat.saved().usage
    assert second is not None
    assert (second.spent_tokens, second.context_tokens) == (200, first.context_tokens)
    chat.agent.fails = LLMError("limit")
    with pytest.raises(LLMError):
        chat.ask("c")
    third = chat.saved().usage
    assert third is not None and third.spent_tokens == 300


# --- compacting ---


@pytest.fixture
def long_chat(chat: Chat) -> Chat:
    chat.agent.text = "Yes [1]. " + "palavra " * 700
    for n in range(6):
        chat.ask(str(n))
    return chat


def test_compacting_changes_what_the_model_reads_and_not_the_conversation(long_chat: Chat) -> None:
    before = long_chat.saved()
    long_chat.conversations.compact("c", threading.Event())
    after = long_chat.saved()
    assert after.compacted is not None and after.compacted.through == "2"
    assert after.exchanges == before.exchanges
    assert before.usage is not None and after.usage is not None
    assert before.usage.context_tokens > LIMIT_TOKENS > after.usage.context_tokens
    assert after.usage.spent_tokens == before.usage.spent_tokens + 35
    long_chat.ask("6")
    asked = long_chat.agent.asked[-1]
    assert asked.digest == after.compacted.digest
    assert [t.text for t in asked.history][::2] == ["question 3", "question 4", "question 5"]
    assert long_chat.saved().compacted == after.compacted


def test_a_question_asked_while_compacting_is_kept(long_chat: Chat) -> None:
    long_chat.writer.meanwhile = lambda: long_chat.ask("6")
    long_chat.conversations.compact("c", threading.Event())
    assert long_chat.ids()[-1] == "6"
    assert long_chat.saved().compacted is not None


def test_a_conversation_is_compacted_once_at_a_time(long_chat: Chat) -> None:
    again = lambda: long_chat.conversations.compact("c", threading.Event())  # noqa: E731
    long_chat.writer.meanwhile = again
    again()
    assert long_chat.writer.calls == 1


def test_a_conversation_deleted_while_compacting_stays_deleted(long_chat: Chat) -> None:
    long_chat.writer.meanwhile = long_chat.delete
    long_chat.conversations.compact("c", threading.Event())
    assert long_chat.store.load("c") is None


def test_compacting_that_fails_is_tried_after_the_next_answer(long_chat: Chat) -> None:
    for error in (LLMError("limit"), LLMCancelled("cancelled")):
        long_chat.writer.fails = error
        long_chat.conversations.compact("c", threading.Event())
        assert long_chat.saved().compacted is None
    long_chat.writer.fails = None
    long_chat.conversations.compact("c", threading.Event())
    assert long_chat.saved().compacted is not None
