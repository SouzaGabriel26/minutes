"""Where the conversations of the chat are kept. Today that is a hidden folder next to the
meetings (`adapters/chats_folder.py`)."""

from typing import Protocol

from minutes.domain.conversation import Conversation


class ConversationError(RuntimeError):
    """A conversation is there but cannot be read. The message is for the user."""


class ConversationStore(Protocol):
    def load(self, conversation_id: str) -> Conversation | None:
        """None when there is none with that id. Raises `ConversationError`."""
        ...

    def save(self, conversation: Conversation) -> None:
        """Atomic: a reader sees the old conversation or the new one. Raises `OSError`."""
        ...
