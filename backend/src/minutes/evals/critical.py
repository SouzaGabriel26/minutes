"""What each eval's numbers depend on, and the fingerprint of it (#90).

CI runs no eval: the transcription needs a Mac with Metal (on a GitHub runner Whisper was
more than 20x slower, #87), search needs its embedding model, and the `claude -p` of the
summary and of the chat's answers runs on the owner's subscription, with no API key in CI.
`minutes eval --record` runs them on a Mac and commits the result with, per eval, the
fingerprint of the critical files it measured, and CI checks that each fingerprint still
matches the code and its verdict passed.

Paths are relative to the repository root; one ending in "/" is a folder. The
lists err on the side of too much: a file listed here that did not matter costs
one more run, a file missing here lets a regression through.
"""

import hashlib
import subprocess
from collections.abc import Iterable, Sequence
from pathlib import Path

TRANSCRIPTION = "transcription"
SUMMARY = "summary"
RETRIEVAL = "retrieval"
ANSWERS = "answers"

_SRC = "backend/src/minutes/"
# The gate itself: a change here can turn a recorded pass into a fail.
_GATE = tuple(
    f"{_SRC}evals/{name}.py" for name in ("all_cli", "gate", "thresholds", "eval_report")
) + ("evals/thresholds.toml",)
# The interpreter and the locked dependencies can move any result.
_ENV = ("backend/pyproject.toml", "backend/uv.lock", "backend/.python-version")
_CODE = (f"{_SRC}domain/", f"{_SRC}text.py", *_GATE, *_ENV)
_SHARED = (*_CODE, "fixtures/meetings/")
# What search is made of, which the chat's answers depend on too.
_SEARCH = (
    *_CODE,
    "fixtures/library/",
    f"{_SRC}fixtures/library.py",
    "setup.sh",  # the embedding model
    *(f"{_SRC}rag/{name}.py" for name in ("chunking", "indexing", "search")),
    *(f"{_SRC}adapters/{name}.py" for name in ("llama_server", "local_folder", "sqlite_index")),
    *(f"{_SRC}ports/{name}.py" for name in ("embedder", "repository", "search_index")),
    *(
        f"{_SRC}formats/{name}.py"
        for name in (
            "library_json",
            "meta_json",
            "notes_md",
            "speakers_json",
            "summary_json",
            "timestamps",
            "transcript_md",
        )
    ),
    f"{_SRC}summary/evidence.py",  # which summaries go in the index
    f"{_SRC}evals/retrieval.py",
)

CRITICAL: dict[str, tuple[str, ...]] = {
    TRANSCRIPTION: (
        *_SHARED,
        f"{_SRC}audio_prep/",
        f"{_SRC}transcription/",
        f"{_SRC}voices/",
        f"{_SRC}fixtures/",  # how the fixtures are rendered
        *(
            f"{_SRC}adapters/{name}.py"
            for name in (
                "whisper_cpp",
                "speech_cli",
                "hub_mirror",
                "speexdsp",
                "ffmpeg",
                "macos_say",
            )
        ),
        *(
            f"{_SRC}ports/{name}.py"
            for name in (
                "audio_converter",
                "chunk_transcriber",
                "echo_canceller",
                "repository",
                "speech",
                "transcriber",
                "voice_engine",
            )
        ),
        f"{_SRC}adapters/local_folder.py",
        *(
            f"{_SRC}formats/{name}.py"
            for name in (
                "ahead_json",
                "audio_names",
                "eval_json",
                "meta_json",
                "script_json",
                "speaker_cache_json",
                "speech_json",
                "timestamps",
                "transcript_md",
                "turns_json",
                "whisper_json",
            )
        ),
        *(
            f"{_SRC}evals/{name}.py"
            for name in ("transcription", "transcription_cli", "attribution", "wer")
        ),
        f"{_SRC}evals/ported_pipeline.py",
        "evals/baselines/transcription.json",
        "setup.sh",  # the Whisper and VAD models
    ),
    SUMMARY: (
        *_SHARED,
        f"{_SRC}summary/",
        "scripts/summary-prompt.md",
        f"{_SRC}adapters/claude_cli.py",
        f"{_SRC}ports/llm.py",
        f"{_SRC}ports/summarizer.py",
        *(
            f"{_SRC}formats/{name}.py"
            for name in (
                "summary_json",
                "transcript_md",
                "notes_md",
                "speakers_json",
                "script_json",
                "timestamps",
            )
        ),
        *(
            f"{_SRC}evals/{name}.py"
            for name in (
                "cli",
                "summary",
                "summary_gate",
                "judge",
                "names",
                "quote_match",
                "ideal_transcript",
                "baseline_json",
            )
        ),
        "evals/baselines/summary.json",
        "evals/baselines/summary.headset.json",
        f"{_SRC}fixtures/",  # attendees and ideal transcripts come from the fixtures
    ),
    RETRIEVAL: (
        *_SEARCH,
        f"{_SRC}evals/retrieval_cli.py",
        f"{_SRC}evals/retrieval_json.py",
        "evals/baselines/retrieval.json",
    ),
    ANSWERS: (
        *_SEARCH,
        *(
            f"{_SRC}rag/{name}.py"
            for name in ("agent", "chat", "citations", "meeting_type", "prompts", "tools")
        ),
        f"{_SRC}adapters/claude_cli.py",
        f"{_SRC}ports/llm.py",
        f"{_SRC}formats/agent_json.py",
        f"{_SRC}formats/type_json.py",
        *(
            f"{_SRC}evals/{name}.py"
            for name in (
                "answer_judge",
                "answers",
                "answers_cli",
                "answers_json",
                "answers_run",
                "retrieval_cli",
            )
        ),
        "evals/baselines/answers.json",
    ),
}


class GitError(Exception):
    pass


def matches(path: str, patterns: Iterable[str]) -> bool:
    return any(path.startswith(p) if p.endswith("/") else path == p for p in patterns)


def affected(changed: Iterable[str]) -> dict[str, bool]:
    """Which evals a set of changed paths can move. The summary eval reads the
    transcripts the transcription makes (the `headset` source), so whatever moves
    the transcription moves the summary too: its recorded verdict must be checked."""
    paths = list(changed)
    hit = {name: any(matches(p, patterns) for p in paths) for name, patterns in CRITICAL.items()}
    hit[SUMMARY] = hit[SUMMARY] or hit[TRANSCRIPTION]
    return hit


def tracked(repo: Path, patterns: Sequence[str]) -> list[str]:
    """The tracked files under `patterns`, sorted."""
    files = _git(repo, "ls-files", "-z", "--", *patterns).split("\0")
    return sorted(f for f in files if f and matches(f, patterns))


def fingerprint(repo: Path, name: str) -> str:
    """sha256 over the path and the content of every tracked file the eval depends
    on, as they are on disk. The same files give the same hash on a Mac and on a
    Linux runner: no timestamps, no git metadata."""
    digest = hashlib.sha256()
    for path in tracked(repo, CRITICAL[name]):
        content = (repo / path).read_bytes()
        digest.update(path.encode() + b"\0" + hashlib.sha256(content).digest())
    return digest.hexdigest()


def uncommitted(repo: Path, name: str) -> list[str]:
    """Critical files with changes git has not committed, untracked ones included:
    a fingerprint of them would describe code no commit holds."""
    output = _git(
        repo, "status", "--porcelain", "-z", "--untracked-files=all", "--", *CRITICAL[name]
    )
    paths: set[str] = set()
    entries = iter(output.split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        paths.add(entry[3:])
        if entry[0] in "RC" or entry[1] in "RC":
            paths.add(next(entries, ""))  # a rename or copy is followed by its source path
    return sorted(p for p in paths if p)


def changed_since(repo: Path, base: str) -> list[str]:
    """Paths changed between `base` and HEAD (both sides of a rename)."""
    return [
        p
        for p in _git(repo, "diff", "--name-only", "--no-renames", f"{base}...HEAD").splitlines()
        if p
    ]


def file_versions(repo: Path, path: str, limit: int) -> list[tuple[str, str]]:
    """(commit, content) of the last `limit` commits that changed `path`, oldest first."""
    commits = _git(repo, "log", f"-n{limit}", "--format=%H", "--", path).split()
    return [(c, _git(repo, "show", f"{c}:{path}")) for c in reversed(commits)]


def head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD").strip()


def _git(repo: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise GitError(f"git {args[0]}: {e}") from e
    if result.returncode != 0:
        raise GitError(f"git {args[0]}: {result.stderr.strip()}")
    return result.stdout
