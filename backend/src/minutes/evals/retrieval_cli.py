"""`minutes eval retrieval`: how well search finds the passages that answer the question
dataset. No LLM call: it costs nothing and gives the same numbers every time on one machine.

Every combination of `--model`, `--chunk-tokens`, `--mode` and `--contexts` is measured, each on an
index of its own in a temporary folder. With none of them it measures what search uses
today, and compares it with the baseline.
"""

import sqlite3
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from itertools import product
from pathlib import Path
from typing import Annotated

import typer

from minutes.adapters.llama_server import DEFAULT_EMBEDDING_MODEL, EMBEDDING_MODELS, LlamaServer
from minutes.adapters.local_folder import LocalFolderRepository
from minutes.adapters.sqlite_index import INDEX_NAME, MAX_NEIGHBOURS, SqliteIndex
from minutes.domain.library import Library
from minutes.domain.search import SearchFilter, SearchHit, SearchMode
from minutes.evals.retrieval import (
    CUTOFFS,
    DEPTH,
    TOKEN_BUDGET,
    QuestionResult,
    RetrievalScore,
    Search,
    evaluate_retrieval,
    groups,
    moved,
    score,
    unreachable,
)
from minutes.evals.retrieval_json import RetrievalSetup, decode_retrieval, encode_retrieval
from minutes.fixtures.library import LIBRARY, MEETINGS
from minutes.formats.library_json import decode_library
from minutes.ports.embedder import Embedder, EmbedderError
from minutes.ports.search_index import SearchIndexError
from minutes.rag.chunking import MAX_CHUNK_TOKENS
from minutes.rag.cli import stop_on_sigterm
from minutes.rag.indexing import refresh_index
from minutes.rag.search import DEFAULT_LIMIT, DEFAULT_MODE, EVERYTHING
from minutes.rag.search import search as find

# backend/src/minutes/evals/retrieval_cli.py -> the repository root
REPO = Path(__file__).resolve().parents[4]
DEFAULT_LIBRARY = REPO / "fixtures" / "library"
BASELINE = REPO / "evals" / "baselines" / "retrieval.json"
TODAY = RetrievalSetup(DEFAULT_EMBEDDING_MODEL, MAX_CHUNK_TOKENS, DEFAULT_MODE)


class Contexts(StrEnum):
    ON = "on"
    OFF = "off"


def retrieval(
    model: Annotated[
        list[str] | None,
        typer.Option(help=f"Embedding model: {', '.join(EMBEDDING_MODELS)}. Repeat to compare."),
    ] = None,
    chunk_tokens: Annotated[
        list[int] | None,
        typer.Option(min=1, help="Most tokens of speech in a chunk. Repeat to compare."),
    ] = None,
    mode: Annotated[
        list[SearchMode] | None, typer.Option(help="How to search. Repeat to compare.")
    ] = None,
    contexts: Annotated[
        list[Contexts] | None,
        typer.Option(
            help="With the LLM's sentence about each chunk, or without. Repeat to compare. The "
            "sentences were written for chunks of today's size."
        ),
    ] = None,
    save: Annotated[
        bool, typer.Option(help="Write this run as the baseline. Only for what search uses today.")
    ] = False,
) -> None:
    """Score search on the question dataset: recall and rank of the right passages, by kind
    of question and language. Reported, not gated."""
    stop_on_sigterm()
    setups = [
        RetrievalSetup(*s)
        for s in product(
            dict.fromkeys(model or [TODAY.model]),
            dict.fromkeys(chunk_tokens or [TODAY.chunk_tokens]),
            dict.fromkeys(mode or [TODAY.mode]),
            dict.fromkeys(c is Contexts.ON for c in contexts or [Contexts.ON]),
        )
    ]
    if unknown := {s.model for s in setups} - set(EMBEDDING_MODELS):
        raise typer.BadParameter(f"unknown embedding model {', '.join(sorted(unknown))}")
    if save and setups != [TODAY]:
        raise typer.BadParameter("--save records what search uses today; drop the other options")
    try:
        library = decode_library((DEFAULT_LIBRARY / LIBRARY).read_text(encoding="utf-8"))
        runs = measure(library, DEFAULT_LIBRARY / MEETINGS, setups, _embedder)
    except (EmbedderError, SearchIndexError, OSError, ValueError, sqlite3.Error) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e

    for setup, run in runs.items():
        typer.echo("")
        for line in report_lines(setup, run):
            typer.echo(line)
    if len(runs) > 1:
        typer.echo("")
        for line in comparison_lines(runs):
            typer.echo(line)
    if TODAY in runs:
        typer.echo("")
        for line in baseline_lines(runs[TODAY].results, BASELINE):
            typer.echo(line)
    if save:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(UTC).replace(microsecond=0)
        BASELINE.write_text(encode_retrieval(TODAY, runs[TODAY].results, now), encoding="utf-8")
        typer.echo(f"\nwrote {BASELINE}")


def _embedder(name: str) -> LlamaServer:
    return LlamaServer(EMBEDDING_MODELS[name])


@dataclass(frozen=True, slots=True)
class RetrievalRun:
    results: tuple[QuestionResult, ...]
    unreachable: tuple[str, ...]  # facts that no chunk holds whole


def measure(
    library: Library,
    meetings: Path,
    setups: Sequence[RetrievalSetup],
    embedder_for: Callable[[str], AbstractContextManager[Embedder]],
) -> dict[RetrievalSetup, RetrievalRun]:
    """Raises `EmbedderError`, `SearchIndexError`, sqlite3.Error, or ValueError for a
    library with a meeting that cannot be indexed."""
    runs: dict[RetrievalSetup, RetrievalRun] = {}
    repo = LocalFolderRepository(meetings)
    indexes = dict.fromkeys((s.model, s.chunk_tokens, s.contexts) for s in setups)
    for model, tokens, contexts in indexes:
        typer.echo(f"STATUS Measuring {model}, chunks of {tokens} tokens")
        with tempfile.TemporaryDirectory() as folder, embedder_for(model) as embedder:
            path = Path(folder) / INDEX_NAME
            with SqliteIndex.create_or_open(path, embedder.id, embedder.dimensions) as index:
                report = refresh_index(repo, index, embedder, lambda _: None, tokens, contexts)
                # One meeting has no summary on purpose; these two mean a broken dataset, and
                # its questions would look like misses of the search.
                if broken := [*report.unreadable, *report.outdated]:
                    raise ValueError(
                        f"cannot index {', '.join(broken)}: run minutes fixtures check"
                    )
                # Far more than the library has, so this is every chunk.
                everything = index.nearest(embedder.embed_query("a"), MAX_NEIGHBOURS, EVERYTHING)
                missing = tuple(unreachable(library, [hit.chunk for hit in everything]))
                for setup in setups:
                    if (setup.model, setup.chunk_tokens, setup.contexts) == (
                        model,
                        tokens,
                        contexts,
                    ):
                        results = evaluate_retrieval(library, _searcher(index, embedder, setup))
                        runs[setup] = RetrievalRun(results, missing)
    return {s: runs[s] for s in setups}


def _searcher(index: SqliteIndex, embedder: Embedder, setup: RetrievalSetup) -> Search:
    def run(text: str, where: SearchFilter, limit: int) -> Sequence[SearchHit]:
        return find(index, embedder, text, where, setup.mode, limit)

    return run


HEADER = "".join(
    f"{title:>9}" for title in ("facts", *(f"@{k}" for k in CUTOFFS), f"@{TOKEN_BUDGET} tok", "MRR")
)


def _row(s: RetrievalScore) -> str:
    values = (*s.recall, s.budget_recall, s.mrr)
    return f"{s.facts:>9}" + "".join(f"{v:>9.2f}" for v in values)


def report_lines(setup: RetrievalSetup, run: RetrievalRun) -> list[str]:
    """One setup: the scores by group, then every fact a default search does not show."""
    lines = [str(setup), f"{'':<18}{HEADER}"]
    lines += [f"{name:<18}{_row(score(rs))}" for name, rs in groups(run.results).items()]
    misses = [
        f"  {r.id} #{i}: " + (f"not in the first {DEPTH}" if f.rank is None else f"place {f.rank}")
        for r in run.results
        for i, f in enumerate(r.facts, 1)
        if f.rank is None or f.rank > DEFAULT_LIMIT
    ]
    if misses:
        lines += [f"Not in the first {DEFAULT_LIMIT} chunks:", *misses]
    if run.unreachable:
        lines += ["In no chunk, so no search can find them:"]
        lines += [f"  {fact}" for fact in run.unreachable]
    return lines


def comparison_lines(runs: Mapping[RetrievalSetup, RetrievalRun]) -> list[str]:
    width = max(len(str(s)) for s in runs)
    lines = [f"{'Compared':<{width}}{HEADER}"]
    return lines + [f"{str(s):<{width}}{_row(score(r.results))}" for s, r in runs.items()]


def baseline_lines(results: Sequence[QuestionResult], path: Path) -> list[str]:
    try:
        setup, before = decode_retrieval(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ["No baseline yet: save one with --save"]
    except (OSError, ValueError) as e:
        return [f"cannot read the baseline in {path}: {e}"]
    lines = [f"Baseline: {setup}", f"{'':<18}{HEADER}"]
    lines += [f"{'baseline':<18}{_row(score(before))}", f"{'now':<18}{_row(score(results))}"]
    for name, facts in zip(("Gained", "Lost"), moved(results, before, DEFAULT_LIMIT), strict=True):
        if facts:
            lines.append(f"{name} in the first {DEFAULT_LIMIT}: {', '.join(facts)}")
    return lines
