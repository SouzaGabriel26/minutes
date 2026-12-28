"""`ConversationStore` over `<recordings>/.chats/<id>.json`, one file per conversation.

The app reads these files when it starts and deletes one when the user deletes the
conversation; only this writes them.
"""

import re
from pathlib import Path

from minutes.adapters.local_folder import write_atomically
from minutes.domain.conversation import Conversation
from minutes.formats.conversation_json import decode_conversation, encode_conversation
from minutes.ports.conversations import ConversationError

CHATS_NAME = ".chats"
# The app's ids are UUIDs. Anything else could name a file outside the folder.
_ID = re.compile(r"[0-9A-Za-z-]{1,64}")


class ChatsFolder:
    def __init__(self, recordings: Path) -> None:
        self._folder = recordings / CHATS_NAME

    def load(self, conversation_id: str) -> Conversation | None:
        try:
            return decode_conversation(self._file(conversation_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            raise ConversationError("This conversation's file cannot be read") from e

    def save(self, conversation: Conversation) -> None:
        file = self._file(conversation.id)
        self._folder.mkdir(exist_ok=True)
        write_atomically(file, encode_conversation(conversation))

    def _file(self, conversation_id: str) -> Path:
        if not _ID.fullmatch(conversation_id):
            raise ConversationError("This is not a conversation's id")
        return self._folder / f"{conversation_id}.json"
