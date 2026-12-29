"""`.chats/<id>.json`, as the app wrote it and as the backend writes it."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from minutes.adapters.chats_folder import CHATS_NAME, ChatsFolder
from minutes.domain.chat import Digest, MeetingState, Moment
from minutes.domain.conversation import Compacted, Status, Usage
from minutes.formats.conversation_json import decode_conversation, encode_conversation
from minutes.ports.conversations import ConversationError

ID = "0B8F6A52-6B0B-4C0E-9B5E-0D3B5E1F7A10"
# What the app's JSONEncoder made of it before the backend kept the conversations: sorted
# keys, `\/` for a slash and no key for nil.
BY_THE_APP = r"""{
  "exchanges" : [
    {
      "asked_at" : "2026-12-26T14:03:11Z",
      "id" : "5B0D2C1E-32F5-4B8E-A2B3-8F6B1C9D0E01",
      "outcome" : "answered",
      "question" : "Quando é o piloto?",
      "sources" : [
        {
          "kind" : "speech",
          "meeting_id" : "2026-10-20 10-00 1:1 Renata",
          "number" : 1,
          "start_ms" : 65000,
          "state" : "searchable",
          "text" : "Na terça, 27\/10.",
          "title" : "1:1 Renata"
        },
        {
          "meeting_id" : "2026-10-29 09-00 Harbor",
          "number" : 2,
          "state" : "not_summarized",
          "text" : "Harbor",
          "title" : "Harbor"
        }
      ],
      "status" : "done",
      "steps" : [
        "Looking through your meetings"
      ],
      "text" : "Na terça [1][2]."
    },
    {
      "asked_at" : "2026-12-26T14:05:00Z",
      "error" : "The answer was cut off",
      "id" : "5B0D2C1E-32F5-4B8E-A2B3-8F6B1C9D0E02",
      "no_index" : false,
      "question" : "E quem disse?",
      "sources" : [

      ],
      "status" : "failed",
      "steps" : [

      ],
      "text" : ""
    }
  ],
  "id" : "0B8F6A52-6B0B-4C0E-9B5E-0D3B5E1F7A10",
  "schema_version" : 1
}"""


def test_reads_a_conversation_the_app_saved_and_writes_the_same() -> None:
    conversation = decode_conversation(BY_THE_APP)
    assert conversation.compacted is None
    first, second = conversation.exchanges
    assert first.sources[0].start_ms == 65_000
    assert first.sources[1].state is MeetingState.NOT_SUMMARIZED
    assert second.status is Status.FAILED
    assert json.loads(encode_conversation(conversation)) == json.loads(BY_THE_APP)


def test_the_digest_is_kept() -> None:
    before = decode_conversation(BY_THE_APP)
    digest = Digest("O piloto é na terça [1].", (Moment("m", 5), Moment("n")))
    after = replace(
        before,
        compacted=Compacted(before.exchanges[0].id, digest),
        meeting_id="m",
        usage=Usage(5, 10, 99),
    )
    assert decode_conversation(encode_conversation(after)) == after


def test_the_folder_keeps_one_file_per_conversation(tmp_path: Path) -> None:
    chats = ChatsFolder(tmp_path)
    assert chats.load(ID) is None
    conversation = decode_conversation(BY_THE_APP)
    chats.save(conversation)
    assert chats.load(ID) == conversation
    assert [f.name for f in (tmp_path / CHATS_NAME).iterdir()] == [f"{ID}.json"]


def test_a_file_that_cannot_be_read_says_so(tmp_path: Path) -> None:
    chats = ChatsFolder(tmp_path)
    (tmp_path / CHATS_NAME).mkdir()
    file = tmp_path / CHATS_NAME / f"{ID}.json"
    for text in ("{", BY_THE_APP.replace('"schema_version" : 1', '"schema_version" : 2')):
        file.write_text(text)
        with pytest.raises(ConversationError):
            chats.load(ID)


def test_an_id_never_leaves_the_folder(tmp_path: Path) -> None:
    for bad in ("../x", "a/b", "", "."):
        with pytest.raises(ConversationError):
            ChatsFolder(tmp_path).load(bad)
