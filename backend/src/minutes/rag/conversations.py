"""The conversations of the chat: asks each question with what was said before it, and saves
the question and its answer. Whoever asks sends only the ids."""

import logging
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime

from minutes.domain.chat import Answer, ChatEvent, Question, Source, Spent, Step, TextPiece
from minutes.domain.conversation import Conversation, Exchange, SavedSource, Status
from minutes.ports.conversations import ConversationError, ConversationStore
from minutes.ports.llm import LLMCancelled, LLMError, LLMProvider, LLMRequest, LLMResponse
from minutes.ports.search_index import IndexNotMadeError
from minutes.rag import memory
from minutes.rag.agent import AgentError
from minutes.rag.chat import Answerer, shown_error
from minutes.rag.citations import without_citations

log = logging.getLogger(__name__)

# How long a question waits for the answer before it, just stopped, to be saved: a little
# over what a `claude` that is told to stop gets to do it.
WAIT_S = 3


class _Counted:
    """An `LLMProvider` that adds up what its calls spent."""

    def __init__(self, llm: LLMProvider) -> None:
        self._llm = llm
        self.tokens = 0

    def complete(self, request: LLMRequest) -> LLMResponse:
        response = self._llm.complete(request)
        self.tokens += response.tokens
        return response

    def stream(self, request: LLMRequest, on_text: Callable[[str], None]) -> LLMResponse:
        response = self._llm.stream(request, on_text)
        self.tokens += response.tokens
        return response


class Conversations:
    def __init__(
        self,
        store: ConversationStore,
        answer: Answerer,
        llm: LLMProvider,  # writes the digests
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = store
        self._answer = answer
        self._llm = llm
        self._now = now
        self._writing = threading.Lock()  # from a load to its save
        self._compacting: set[str] = set()
        # By conversation: the exchange being answered, and whether it has ended.
        self._answering: dict[str, tuple[str, threading.Event]] = {}

    def ask(self, question: Question, cancel: threading.Event) -> Iterator[ChatEvent]:
        """The answer's events. The exchange is saved when it starts and when it ends,
        however it ends, and before its `Answer` is given. Raises what the answerer does,
        and `ConversationError`."""
        if not question.text.strip():
            raise AgentError("The question is empty")
        self._wait_for_the_last(question)
        is_over = threading.Event()
        self._answering[question.conversation_id] = (question.exchange_id, is_over)
        try:
            yield from self._ask(question, cancel)
        finally:
            is_over.set()

    def _wait_for_the_last(self, question: Question) -> None:
        """What was written of a stopped answer is part of what was said."""
        last, ended = self._answering.get(question.conversation_id, (None, None))
        if ended and last not in {*question.replaces, question.exchange_id}:
            ended.wait(WAIT_S)

    def _ask(self, question: Question, cancel: threading.Event) -> Iterator[ChatEvent]:
        earlier, exchange = self._begin(question, cancel)
        steps: list[str] = []
        text: list[str] = []
        spent = 0
        ended = replace(exchange, status=Status.STOPPED)
        try:
            for event in self._answer(memory.with_memory(question.text, earlier), cancel):
                match event:
                    case Spent():
                        spent += event.tokens
                        continue  # the app reads the total in the file
                    case Step():
                        steps.append(event.label)
                    case TextPiece():
                        text.append(event.text)
                    case Answer():
                        ended = replace(
                            exchange,
                            status=Status.DONE,
                            steps=tuple(steps),
                            text=event.text,
                            outcome=event.outcome,
                            sources=tuple(map(_saved, event.sources)),
                        )
                        self._end(question.conversation_id, ended, spent)
                yield event
        except LLMCancelled:
            raise
        except Exception as e:
            if not cancel.is_set():  # or it failed because it was being stopped
                ended = replace(
                    exchange,
                    status=Status.FAILED,
                    error=shown_error(e),
                    no_index=isinstance(e, IndexNotMadeError),
                )
            raise
        finally:
            if ended.status is not Status.DONE:
                # The sources come with the end, so in a cut answer the `[n]` name nothing.
                cut = without_citations("".join(text))
                self._end(
                    question.conversation_id, replace(ended, steps=tuple(steps), text=cut), spent
                )

    def compact(self, conversation_id: str, cancel: threading.Event) -> None:
        """Shortens what the model reads of a conversation that got long. Nobody waits for
        it: when it fails, the next answer tries again."""
        with self._writing:
            if conversation_id in self._compacting:
                return
            self._compacting.add(conversation_id)
        try:
            conversation = self._store.load(conversation_id)
            if conversation is None:
                return
            llm = _Counted(self._llm)
            compacted = memory.compact(llm, conversation, cancel)
            if not llm.tokens and not compacted:
                return
            with self._writing:
                # Again, since a question may have been asked meanwhile, or the
                # conversation deleted.
                current = self._store.load(conversation_id)
                if current is None:
                    return
                if compacted and any(e.id == compacted.through for e in current.exchanges):
                    current = replace(current, compacted=compacted)
                self._store.save(replace(current, usage=memory.used(current, llm.tokens)))
        except LLMCancelled:
            pass
        except (LLMError, ConversationError, OSError) as e:
            log.warning("the conversation was not compacted: %s", e)
        finally:
            with self._writing:
                self._compacting.discard(conversation_id)

    def _begin(self, question: Question, cancel: threading.Event) -> tuple[Conversation, Exchange]:
        """Saves the question. Gives the conversation before it."""
        exchange = Exchange(question.exchange_id, question.text.strip(), self._now())
        with self._writing:
            if cancel.is_set():
                # While it waited. The conversation may be deleted by now, and would come back.
                raise LLMCancelled("cancelled")
            earlier = self._store.load(question.conversation_id) or Conversation(
                question.conversation_id, meeting_id=question.meeting_id
            )
            if earlier.meeting_id != question.meeting_id:
                # What was said in one scope must not reach an answer in another.
                raise ConversationError("This conversation is about something else")
            exchanges = [
                # Its server ended before it did.
                replace(e, status=Status.STOPPED) if e.status is Status.ANSWERING else e
                for e in earlier.exchanges
            ]
            # Its own id too: the app sends a question again when the connection was lost.
            if exchanges and exchanges[-1].id in {*question.replaces, exchange.id}:
                exchanges.pop()
            earlier = replace(earlier, exchanges=tuple(exchanges))
            self._save(replace(earlier, exchanges=(*exchanges, exchange)))
        return earlier, exchange

    def _end(self, conversation_id: str, exchange: Exchange, spent: int) -> None:
        with self._writing:
            try:
                conversation = self._store.load(conversation_id)
            except ConversationError as e:
                log.error("the answer was not saved: %s", e)
                return
            if conversation is None:  # deleted while it was being answered
                return
            # One that was asked again meanwhile is not there, but it was paid for.
            exchanges = tuple(
                exchange if e.id == exchange.id else e for e in conversation.exchanges
            )
            conversation = replace(conversation, exchanges=exchanges)
            self._save(replace(conversation, usage=memory.used(conversation, spent)))

    def _save(self, conversation: Conversation) -> None:
        """An answer is worth having even when the disk is full."""
        try:
            self._store.save(conversation)
        except OSError as e:
            log.error("the conversation was not saved: %s", e)


def _saved(s: Source) -> SavedSource:
    return SavedSource(s.number, s.meeting_id, s.title, s.state, s.text, s.kind, s.start_ms)
