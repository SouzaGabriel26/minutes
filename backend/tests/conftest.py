"""Shared sample data: a tiny valid meeting script, as a domain object and as
the draft JSON an LLM would return for it."""

import json
import shutil
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from chat_fakes import LIBRARY, index_folder
from minutes.adapters.sqlite_index import INDEX_NAME, SqliteIndex
from minutes.domain.script import (
    ActionItem,
    Decision,
    MeetingKind,
    MeetingScript,
    Participant,
    ScriptNote,
    ScriptTurn,
)


def sample_draft() -> dict[str, Any]:
    return {
        "title": "Sync de lançamento",
        "topic": "Data do lançamento do app",
        "you": "ana",
        "participants": [
            {"id": "ana", "name": "Ana Souza", "role": "Gerente de engenharia"},
            {"id": "bruno", "name": "Bruno Lima", "role": "Engenheiro mobile"},
        ],
        "turns": [
            {"id": "t1", "speaker": "ana", "text": "Bruno, conseguimos lançar na sexta?"},
            {
                "id": "t2",
                "speaker": "bruno",
                "text": "Acho que sim. Eu termino os testes de pagamento até quinta.",
            },
            {
                "id": "t3",
                "speaker": "ana",
                "text": "Fechado, então: lançamos na sexta, dia vinte.",
                "overlaps_previous": True,
            },
        ],
        "notes": [{"after_turn": "t3", "text": "lançamento sexta 20/11"}],
        "decisions": [
            {
                "text": "O app será lançado na sexta, 20/11.",
                "turn": "t3",
                "quote": "lançamos na sexta",
            }
        ],
        "action_items": [
            {
                "owner": "bruno",
                "task": "Terminar os testes de pagamento",
                "due": "2026-11-19",
                "turn": "t2",
                "quote": "eu termino os testes de pagamento até quinta",
            }
        ],
    }


def sample_draft_json() -> str:
    return json.dumps(sample_draft(), ensure_ascii=False)


@pytest.fixture
def script() -> MeetingScript:
    return MeetingScript(
        id="sample-pt",
        kind=MeetingKind.ONE_ON_ONE,
        language="pt",
        title="Sync de lançamento",
        date=date(2026, 11, 16),
        topic="Data do lançamento do app",
        you="ana",
        participants=(
            Participant("ana", "Ana Souza", "Gerente de engenharia"),
            Participant("bruno", "Bruno Lima", "Engenheiro mobile"),
        ),
        turns=(
            ScriptTurn("t1", "ana", "Bruno, conseguimos lançar na sexta?"),
            ScriptTurn(
                "t2", "bruno", "Acho que sim. Eu termino os testes de pagamento até quinta."
            ),
            ScriptTurn("t3", "ana", "Fechado, então: lançamos na sexta, dia vinte.", True),
        ),
        notes=(ScriptNote("t3", "lançamento sexta 20/11"),),
        decisions=(Decision("O app será lançado na sexta, 20/11.", "t3", "lançamos na sexta"),),
        action_items=(
            ActionItem(
                "bruno",
                "Terminar os testes de pagamento",
                date(2026, 11, 19),
                "t2",
                "eu termino os testes de pagamento até quinta",
            ),
        ),
    )


@pytest.fixture(scope="session")
def library(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The question dataset's meetings, indexed. Read only."""
    root = tmp_path_factory.mktemp("library") / "meetings"
    shutil.copytree(LIBRARY, root)
    index_folder(root)
    return root


@pytest.fixture
def library_index(library: Path) -> Iterator[SqliteIndex]:
    with SqliteIndex.open(library / INDEX_NAME, "fake") as opened:
        yield opened
