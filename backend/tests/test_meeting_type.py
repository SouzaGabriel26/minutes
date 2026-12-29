"""What kind of meeting it was: the LLM call, the file and what the agent sees."""

import shutil
from pathlib import Path

import pytest

from chat_fakes import LIBRARY, NOW, TypingLLM, index_folder, tools
from minutes.adapters.local_folder import TYPE, LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.domain.chat import ListMeetings
from minutes.domain.meeting_type import MeetingType
from minutes.formats.type_json import decode_type, encode_type
from minutes.rag.meeting_type import MeetingTypeError, find_type, types_in_use

KICKOFF = "2026-09-28-kickoff"
RENATA = "2026-10-02-one-on-one-renata"
NO_SUMMARY = "2026-10-29-harbor-sync"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for meeting in (KICKOFF, RENATA, NO_SUMMARY):
        shutil.copytree(LIBRARY / meeting, tmp_path / meeting, ignore=lambda *_: {TYPE})
    return tmp_path


def find(root: Path, llm: TypingLLM, meeting: str = KICKOFF) -> MeetingType:
    return find_type(LocalFolderRepository(root), meeting, llm, lambda _: None)


def test_the_file_reads_back_and_refuses_what_it_does_not_know() -> None:
    made = MeetingType("reunião de 1:1", "user")
    assert decode_type(encode_type(made)) == made
    with pytest.raises(ValueError):
        decode_type('{"schema_version": 1, "name": "x", "source": "llm", "more": 1}')
    with pytest.raises(ValueError):
        decode_type('{"schema_version": 1, "name": " ", "source": "llm"}')


def test_the_type_is_found_from_the_summary_and_only_once(root: Path) -> None:
    llm = TypingLLM()
    assert find(root, llm) == MeetingType("kickoff", "llm")
    assert LocalFolderRepository(root).load_type(KICKOFF) == MeetingType("kickoff", "llm")
    summary = (root / KICKOFF / "summary.md").read_text(encoding="utf-8")
    assert llm.requests[0].prompt.startswith("Types already in use: none yet\nTitle: ")
    assert summary in llm.requests[0].prompt
    assert find(root, TypingLLM("other")).name == "kickoff"


def test_the_types_in_use_are_offered_and_kept_as_they_are_spelled(root: Path) -> None:
    repo = LocalFolderRepository(root)
    repo.save_type(RENATA, MeetingType("Kick-off", "user"))
    llm = TypingLLM("kick off")
    assert find(root, llm) == MeetingType("Kick-off", "llm")
    assert "Types already in use: Kick-off\n" in llm.requests[0].prompt
    assert types_in_use(repo) == ["Kick-off"]


def test_a_long_type_the_user_made_can_be_reused(root: Path) -> None:
    long = "Quarterly planning with the whole logistics team"
    LocalFolderRepository(root).save_type(RENATA, MeetingType(long, "user"))
    assert find(root, TypingLLM(long)) == MeetingType(long, "llm")


def test_a_type_the_user_set_wins_also_while_the_llm_works(root: Path) -> None:
    repo = LocalFolderRepository(root)
    mine = MeetingType("start", "user")
    assert find(root, TypingLLM(before_answer=lambda: repo.save_type(KICKOFF, mine))) == mine
    assert repo.load_type(KICKOFF) == mine


@pytest.mark.parametrize("answer", ["", "  ", "a meeting in which the team starts a new project"])
def test_an_answer_that_is_no_type_saves_nothing(root: Path, answer: str) -> None:
    with pytest.raises(MeetingTypeError):
        find(root, TypingLLM(answer))
    assert not (root / KICKOFF / TYPE).exists()


def test_a_damaged_file_is_replaced(root: Path) -> None:
    (root / KICKOFF / TYPE).write_text("{", encoding="utf-8")
    assert find(root, TypingLLM()).name == "kickoff"


def test_the_agent_sees_the_type(root: Path) -> None:
    LocalFolderRepository(root).save_type(KICKOFF, MeetingType("kickoff", "llm"))
    index_folder(root)
    with SqliteIndex.open(root / INDEX_NAME, "fake") as index:
        lines = tools(root, index).run(ListMeetings(until=NOW.date())).splitlines()
    assert ["type: kickoff" in line for line in lines if KICKOFF in line] == [True]
    assert sum("type: " in line for line in lines) == 1
