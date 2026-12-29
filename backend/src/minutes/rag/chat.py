"""Puts the agent together with the real adapters, for its two doors: `minutes ask` and
`minutes serve`."""

import sqlite3
import threading
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

from minutes.adapters.claude_cli import ClaudeCLI
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.domain.chat import Ask, ChatEvent
from minutes.ports.conversations import ConversationError
from minutes.ports.embedder import Embedder, EmbedderError
from minutes.ports.llm import LLMError, LLMProvider
from minutes.ports.repository import MeetingNotFoundError
from minutes.ports.search_index import SearchIndexError
from minutes.rag.agent import AgentError, answer_question
from minutes.rag.tools import MeetingTools

# From the spike (#118): fast enough for a chat, and faster than Haiku, which writes more.
CHAT_MODEL = "sonnet"
CHAT_EFFORT = "low"

Answerer = Callable[[Ask, threading.Event], Iterator[ChatEvent]]


def chat_llm(model: str = CHAT_MODEL) -> LLMProvider:
    return ClaudeCLI(model=model, effort=CHAT_EFFORT, safe_mode=True)


def answerer(
    recordings: Path, embedder: Embedder, llm: LLMProvider, now: datetime | None = None
) -> Answerer:
    """Answers one question at a time or several at once. The index is opened for each, so
    a question sees the meetings indexed since the last one. `now` is for asking about a
    library whose "this week" is in the past; its UTC offset is then the user's."""

    def answer(ask: Ask, cancel: threading.Event) -> Iterator[ChatEvent]:
        with SqliteIndex.open(recordings / INDEX_NAME, embedder.id) as index:
            tools = MeetingTools(
                LocalFolderRepository(recordings),
                index,
                embedder,
                ask.meeting_id,
                None if now is None else now.tzinfo,
            )
            yield from answer_question(llm, tools, ask, now or datetime.now().astimezone(), cancel)

    return answer


def error_message(error: Exception) -> str | None:
    """What to tell the user, or None for an error nobody expected."""
    match error:
        case MeetingNotFoundError():
            return f"There is no meeting {error}"
        case sqlite3.Error():
            # SQLite gives a damaged word index the same error class as a locked file.
            hint = "" if "locked" in str(error) else " — run minutes index --rebuild"
            return f"cannot read the search index: {error}{hint}"
        case AgentError() | ConversationError() | LLMError() | EmbedderError() | SearchIndexError():
            return str(error)
        case _:
            return None


def shown_error(error: Exception) -> str:
    """`error_message`, with words for an error nobody expected."""
    return error_message(error) or "Something went wrong while answering"
