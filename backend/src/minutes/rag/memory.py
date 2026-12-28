"""What the model reads of a conversation.

Every message goes along whole until they pass a limit. Then the older ones are compacted:
one LLM call writes a digest that stands for them from the next question on, and the last
exchanges stay as they were. The saved conversation loses nothing, only the model reads less.
"""

import logging
import threading

from minutes.domain.chat import Ask, ChatTurn, Digest, Moment, Role
from minutes.domain.conversation import Compacted, Conversation, Exchange, Usage
from minutes.ports.llm import LLMProvider, LLMRequest
from minutes.rag import prompts
from minutes.rag.citations import CitationFilter, replace_citations

log = logging.getLogger(__name__)

# The conversation is read by every call of a question, three or so, next to a few thousand
# tokens of results. The question dataset's exchanges take about 170 each,
# so this much is some 60 of those, and fewer when the answers are long.
LIMIT_TOKENS = 10_000
# Exchanges that stay whole, so "and who decided that?" still has the answer it is about.
KEPT = 3
# What is sent when compacting did not work, or has not run yet: the newest that fit.
MOST_TOKENS = 2 * LIMIT_TOKENS
# Less than this in the older exchanges is not worth a call. The last ones can pass the limit
# by themselves, and then every short exchange before them would cost one.
WORTH_TOKENS = 1_500
# Read by one digest call, so one always ends in time. What is left goes into the next.
READ_TOKENS = 30_000
# There is no tokenizer to ask. Low for English and about right for Portuguese, so the
# limit comes early rather than late.
CHARS_PER_TOKEN = 3
TIMEOUT_S = 120


def tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN


def with_memory(question: str, conversation: Conversation) -> Ask:
    """`question`, asked after everything in `conversation`."""
    digest, pending = _split(conversation)
    left = MOST_TOKENS - (tokens(prompts.digest(digest)) if digest else 0)
    turns: list[ChatTurn] = []
    left_out = False
    for exchange in reversed(pending):
        both = _turns(exchange)
        left -= _size(both)
        if left < 0 and turns:  # the last one goes along whatever its size
            left_out = True
            break
        turns[:0] = both
    if left_out:
        log.warning("the conversation is too long: its oldest messages were left out")
    return Ask(question, conversation.meeting_id, tuple(turns), digest, left_out)


def used(conversation: Conversation, spent: int) -> Usage:
    """`conversation.usage` after `spent` more tokens, and with what is in it now."""
    before = conversation.usage.spent_tokens if conversation.usage else 0
    return Usage(context_tokens(conversation), LIMIT_TOKENS, before + spent)


def context_tokens(conversation: Conversation) -> int:
    """What the limit is about: the digest and the messages it does not cover."""
    digest, pending = _split(conversation)
    return (tokens(prompts.digest(digest)) if digest else 0) + sum(
        _size(_turns(e)) for e in pending
    )


def compact(
    llm: LLMProvider,
    conversation: Conversation,
    cancel: threading.Event | None = None,
    limit: int = LIMIT_TOKENS,
) -> Compacted | None:
    """The digest to use from now on, or None when the conversation is short enough or the
    digest came out unusable. Raises `LLMError` and `LLMCancelled`."""
    digest, pending = _split(conversation)
    before = tokens(prompts.digest(digest)) if digest else 0
    if context_tokens(conversation) <= limit:
        return None
    older: list[Exchange] = []
    size = 0
    for exchange in pending[:-KEPT]:
        more = _size(_turns(exchange))
        if older and size + more > READ_TOKENS:
            break
        older.append(exchange)
        size += more
    if size < WORTH_TOKENS:
        return None
    numbers: dict[Moment, int] = {}  # each source once, over all the messages
    parts = []
    if digest:
        parts += ["# Notes from before", _numbered(digest.text, digest.sources, numbers), ""]
    parts.append("# Messages")
    for exchange in older:
        text = _numbered(" ".join(exchange.text.split()), _moments(exchange), numbers)
        parts += [f"User: {' '.join(exchange.question.split())}", f"Minutes: {text}"]
    if numbers:
        parts += ["", "# Sources", *(f"[{n}] {prompts.place(m)}" for m, n in numbers.items())]
    request = LLMRequest(
        prompt="\n".join(parts),
        system=prompts.COMPACT,
        purpose="compact",
        timeout_s=TIMEOUT_S,
        cancel=cancel,
    )
    moments = {n: m for m, n in numbers.items()}
    # Also takes out a number that is no source, as it does in an answer.
    citations = CitationFilter(moments)
    text = (citations.feed(llm.complete(request).text) + citations.finish()).strip()
    new = Digest(text, tuple(moments[n] for n in citations.cited))
    after, replaced = tokens(prompts.digest(new)), before + size
    if not text or after >= replaced:
        log.warning("the digest is not usable: %d tokens for %d", after, replaced)
        return None
    log.info("compacted %d exchanges: %d tokens for %d", len(older), after, replaced)
    return Compacted(older[-1].id, new)


def _split(conversation: Conversation) -> tuple[Digest | None, list[Exchange]]:
    """The digest, and the answered exchanges it does not cover."""
    digest, exchanges = None, conversation.exchanges
    compacted = conversation.compacted
    ids = [e.id for e in exchanges]
    if compacted is not None and compacted.through in ids:
        digest = compacted.digest
        exchanges = exchanges[ids.index(compacted.through) + 1 :]
    return digest, [e for e in exchanges if e.text.strip()]


def _turns(exchange: Exchange) -> list[ChatTurn]:
    return [
        ChatTurn(Role.USER, exchange.question),
        ChatTurn(Role.ASSISTANT, exchange.text, _moments(exchange)),
    ]


def _moments(exchange: Exchange) -> tuple[Moment, ...]:
    return tuple(Moment(s.meeting_id, s.start_ms) for s in exchange.sources)


def _size(turns: list[ChatTurn]) -> int:
    return sum(tokens(prompts.turn(t)) for t in turns)


def _numbered(text: str, sources: tuple[Moment, ...], numbers: dict[Moment, int]) -> str:
    """`text`, whose `[n]` is `sources[n - 1]`, citing by `numbers` instead."""
    for source in sources:
        numbers.setdefault(source, len(numbers) + 1)
    return replace_citations(text, {n: f"[{numbers[s]}]" for n, s in enumerate(sources, 1)})
