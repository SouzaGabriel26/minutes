import subprocess
from pathlib import Path

import pytest

from minutes.evals import critical
from minutes.evals.critical import ANSWERS, RETRIEVAL, SUMMARY, TRANSCRIPTION

MERGE = "backend/src/minutes/transcription/merge.py"
PROMPT = "scripts/summary-prompt.md"
README = "README.md"
ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "backend/src/minutes/"
# Modules no recorded eval vouches for, and why. A new module goes in `critical.CRITICAL`
# when it can move an eval's numbers, and here only when it cannot.
NOT_MEASURED = {
    "cli.py": "wires the commands together",
    "rag/cli.py": "wires `minutes index` and `minutes search`",
    "rag/chat_cli.py": "wires `minutes ask` and `minutes serve`",
    "rag/enrich_cli.py": "wires `minutes enrich` and `minutes prepare`",
    # The answer eval asks each question alone. `minutes eval memory` measures long
    # conversations, but it only reports.
    "api.py": "the chat's server: tests only",
    "rag/memory.py": "long conversations: `minutes eval memory`, not gated",
    "rag/conversations.py": "long conversations: `minutes eval memory`, not gated",
    "ports/conversations.py": "saved conversations: tests only",
    "adapters/chats_folder.py": "saved conversations: tests only",
    "formats/chat_json.py": "the chat's protocol: tests only",
    "formats/conversation_json.py": "saved conversations: tests only",
    # Around the evals, not in the numbers they record.
    "evals/calibration.py": "reported only",
    "evals/ci_cli.py": "checks the recorded run",
    "evals/cost_cli.py": "`minutes eval cost`, reported only",
    "evals/job_cost.py": "`minutes eval cost`, reported only",
    "ports/process_memory.py": "`minutes eval cost`, reported only",
    "adapters/macos_footprint.py": "`minutes eval cost`, reported only",
    "evals/critical.py": "lists the critical files",
    "evals/end_to_end.py": "`minutes run`",
    "evals/history.py": "shows the recorded runs",
    "evals/memory.py": "reported only",
    "evals/recorded.py": "writes and checks the recorded run",
    "evals/report.py": "prints the summary eval",
    "evals/run_cli.py": "`minutes run`",
}


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for path in (MERGE, PROMPT, README):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(f"{path}\n", encoding="utf-8")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base")
    return tmp_path


def moved(*changed: str) -> set[str]:
    return {name for name, hit in critical.affected(changed).items() if hit}


def test_each_eval_is_affected_only_by_its_own_paths() -> None:
    assert moved("fixtures/meetings/daily-en/script.json") == {TRANSCRIPTION, SUMMARY}
    assert moved("fixtures/library/library.json") == {RETRIEVAL, ANSWERS}
    assert moved("backend/src/minutes/rag/prompts.py") == {ANSWERS}
    assert moved("backend/src/minutes/rag/search.py") == {RETRIEVAL, ANSWERS}
    assert moved(README, "frontend/Sources/App.swift") == set()
    # The recorded result and its transcripts move nothing: a run writes them.
    assert moved("evals/results/latest.json") == set()
    assert moved("evals/transcripts/headset/daily-en/transcript.md") == set()


def test_a_transcription_change_moves_the_summary_too() -> None:
    # The summary is gated on the headset transcripts the transcription makes.
    assert moved(MERGE) == {TRANSCRIPTION, SUMMARY}
    assert moved(PROMPT) == {SUMMARY}


def test_every_critical_path_exists_in_this_repository() -> None:
    for patterns in critical.CRITICAL.values():
        for p in patterns:
            assert (ROOT / p).exists(), p


def test_every_module_is_critical_or_says_why_not() -> None:
    # Critical for one eval is enough here: this does not see that a second one uses the
    # module too. It reads tracked files, so a new one counts once it is in git.
    modules = {
        path.removeprefix(PACKAGE)
        for path in critical.tracked(ROOT, [PACKAGE])
        if path.endswith(".py") and not path.endswith("__init__.py")
    }
    measured = {
        m
        for m in modules
        if any(critical.matches(PACKAGE + m, p) for p in critical.CRITICAL.values())
    }
    assert modules - measured == set(NOT_MEASURED)


def test_the_fingerprint_follows_critical_content_only(repo: Path) -> None:
    before = critical.fingerprint(repo, TRANSCRIPTION)
    assert len(before) == 64
    (repo / README).write_text("other\n", encoding="utf-8")
    (repo / PROMPT).write_text("other\n", encoding="utf-8")
    assert critical.fingerprint(repo, TRANSCRIPTION) == before
    (repo / MERGE).write_text("changed\n", encoding="utf-8")
    assert critical.fingerprint(repo, TRANSCRIPTION) != before


def test_uncommitted_lists_changed_and_new_critical_files(repo: Path) -> None:
    assert critical.uncommitted(repo, TRANSCRIPTION) == []
    (repo / MERGE).write_text("changed\n", encoding="utf-8")
    new = repo / "backend/src/minutes/voices/new.py"
    new.parent.mkdir(parents=True)
    new.write_text("x\n", encoding="utf-8")
    (repo / README).write_text("other\n", encoding="utf-8")
    assert critical.uncommitted(repo, TRANSCRIPTION) == [
        "backend/src/minutes/transcription/merge.py",
        "backend/src/minutes/voices/new.py",
    ]


def test_changed_since_a_base(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "feature")
    (repo / PROMPT).write_text("changed\n", encoding="utf-8")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "prompt")
    assert critical.changed_since(repo, "main") == [PROMPT]
    with pytest.raises(critical.GitError):
        critical.changed_since(repo, "no-such-ref")


def test_changed_since_names_both_sides_of_a_rename(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", "feature")
    git(repo, "mv", MERGE, "elsewhere.py")  # out of a critical folder
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "move")
    assert sorted(critical.changed_since(repo, "main")) == [MERGE, "elsewhere.py"]
    assert critical.affected(critical.changed_since(repo, "main"))[TRANSCRIPTION]


def test_uncommitted_names_both_sides_of_a_rename(repo: Path) -> None:
    git(repo, "mv", MERGE, "backend/src/minutes/transcription/merged.py")
    assert critical.uncommitted(repo, TRANSCRIPTION) == [
        "backend/src/minutes/transcription/merge.py",
        "backend/src/minutes/transcription/merged.py",
    ]
