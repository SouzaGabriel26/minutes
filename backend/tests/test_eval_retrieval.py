"""The retrieval eval, on hand-made chunks and on the dataset with a fake embedding model."""

import shutil
from collections.abc import Sequence
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from minutes.cli import app
from minutes.domain.chunk import ChunkKind, MeetingChunk
from minutes.domain.library import Fact, Library, Passage, Question, QuestionKind
from minutes.domain.search import SearchFilter, SearchHit, SearchMode
from minutes.evals import retrieval_cli
from minutes.evals.retrieval import (
    FactResult,
    QuestionResult,
    evaluate_retrieval,
    groups,
    holds,
    moved,
    score,
    unreachable,
)
from minutes.evals.retrieval_cli import baseline_lines, measure, report_lines
from minutes.evals.retrieval_json import RetrievalSetup, decode_retrieval, encode_retrieval
from minutes.formats.library_json import decode_library
from minutes.ports.embedder import Document, EmbedderError

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)
WORDS = RetrievalSetup("fake", 300, SearchMode.WORDS)


class FakeEmbedder:
    """The vector counts a few letters."""

    id = "fake"
    dimensions = 5

    def embed_documents(self, documents: Sequence[Document]) -> list[list[float]]:
        return [self.embed_query(d.text) for d in documents]

    def embed_query(self, text: str) -> list[float]:
        return [1.0 + text.count(c) for c in "aeiou"]


def chunk(
    text: str,
    span: tuple[int, int] | None = (0, 1000),
    kind: ChunkKind = ChunkKind.SPEECH,
    meeting: str = "m1",
) -> MeetingChunk:
    start, end = span or (None, None)
    return MeetingChunk(kind, text, meeting, "Sync", NOW, (), (), start, end)


def question(*facts: Fact, id: str = "q", scope: str | None = None) -> Question:
    kind = QuestionKind.DECISION if facts else QuestionKind.OFF_TOPIC
    return Question(id, kind, "en", scope, "when?", "Friday", facts)


def fact(quote: str, *more: Passage, at_ms: int = 500) -> Fact:
    return Fact(quote, (Passage("m1", "speech", at_ms, quote), *more))


def result(id: str, *ranks: int | None, kind: str = "decision", lang: str = "en") -> QuestionResult:
    facts = tuple(FactResult(r, None if r is None else r * 100) for r in ranks)
    return QuestionResult(id, kind, lang, facts)


def test_a_chunk_holds_a_passage_of_the_same_source_moment_and_words() -> None:
    passage = Passage("m1", "speech", 500, "on Friday, then")
    assert holds(chunk("Ana: So ON FRIDAY then."), passage)
    assert not holds(chunk("Ana: on Fridays then"), passage)
    assert not holds(chunk("on Friday, then", (600, 900)), passage)
    assert not holds(chunk("on Friday, then", None), passage)
    assert not holds(chunk("on Friday, then", kind=ChunkKind.NOTE), passage)
    assert not holds(chunk("on Friday, then", meeting="m2"), passage)


def test_a_fact_is_found_at_its_best_passage_and_counts_the_text_read() -> None:
    note = Passage("m1", "note", 700, "ship Friday")
    hits = [
        SearchHit(chunk("x" * 40), 0, 3),
        SearchHit(chunk("ship Friday", (700, 700), ChunkKind.NOTE), 1, 2),
        SearchHit(chunk("we ship on Friday"), 2, 1),
    ]
    asked: list[SearchFilter] = []

    def search(text: str, where: SearchFilter, limit: int) -> list[SearchHit]:
        asked.append(where)
        return hits

    library = Library(
        NOW,
        (),
        (
            question(fact("ship on Friday", note), fact("never said"), scope="m1"),
            question(id="off-topic"),
        ),
    )
    (only,) = evaluate_retrieval(library, search)
    # 40 and 11 characters are 12.75 tokens, rounded up
    assert only.facts == (FactResult(2, 13), FactResult(None, None))
    assert asked == [SearchFilter(meetings=frozenset({"m1"}))]
    assert unreachable(library, [h.chunk for h in hits]) == ["q: never said"]


def test_the_score_weighs_every_fact_the_same() -> None:
    total = score([result("a", 1, 9, None), result("b", 20)])
    assert total.facts == 4
    assert total.recall == (0.25, 0.25, 0.5)
    assert total.budget_recall == 0.5
    assert total.mrr == pytest.approx((1 + 1 / 9 + 0.05) / 4)
    with pytest.raises(ValueError):
        score([])


def test_groups_are_everything_then_kinds_then_languages() -> None:
    a, b = result("a", 1), result("b", 2, kind="task", lang="pt")
    assert groups([a, b]) == {"all": [a, b], "decision": [a], "task": [b], "en": [a], "pt": [b]}


def test_moved_lists_the_facts_that_crossed_the_cutoff() -> None:
    before = [result("a", 1, 12, None), result("b", 3), result("changed", 1)]
    now = [result("a", 11, 10, None), result("b", 9), result("changed", 50, 50), result("new", 1)]
    assert moved(now, before, 10) == (["a #2"], ["a #1"])


def test_the_baseline_reads_back(tmp_path: Path) -> None:
    results = (result("a", 1, None), result("b", 12))
    text = encode_retrieval(WORDS, results, NOW)
    assert decode_retrieval(text) == (WORDS, results)
    path = tmp_path / "retrieval.json"
    assert baseline_lines(results, path) == ["No baseline yet: save one with --save"]
    path.write_text(text, encoding="utf-8")
    lines = baseline_lines([result("a", 1, 2), result("b", 12)], path)
    assert lines[-1] == "Gained in the first 10: a #2"
    path.write_text("{}", encoding="utf-8")
    assert baseline_lines(results, path)[0].startswith("cannot read the baseline")


def test_the_dataset_is_measured_for_every_setup() -> None:
    folder = retrieval_cli.DEFAULT_LIBRARY
    library = decode_library((folder / "library.json").read_text(encoding="utf-8"))
    setups = [RetrievalSetup("fake", n, m) for n in (150, 300) for m in SearchMode]
    runs = measure(library, folder / "meetings", setups, lambda _: nullcontext(FakeEmbedder()))
    assert list(runs) == setups
    assert all(r.unreachable == () for r in runs.values())
    assert len({score(r.results) for r in runs.values()}) == len(setups)
    # Exact words need no model, so this number is the real one.
    words = score(runs[WORDS].results)
    assert words.facts == 70
    assert words.recall[-1] > 0.8
    assert report_lines(WORDS, runs[WORDS])[2].startswith("all ")


def test_a_meeting_that_cannot_be_indexed_stops_the_eval(tmp_path: Path) -> None:
    folder = retrieval_cli.DEFAULT_LIBRARY
    library = decode_library((folder / "library.json").read_text(encoding="utf-8"))
    shutil.copytree(folder / "meetings" / "2026-09-28-kickoff", tmp_path / "kickoff")
    (tmp_path / "kickoff" / "summary.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="cannot index kickoff"):
        measure(library, tmp_path, [WORDS], lambda _: nullcontext(FakeEmbedder()))


def test_the_command_refuses_what_it_cannot_measure(monkeypatch: pytest.MonkeyPatch) -> None:
    run = CliRunner().invoke
    assert run(app, ["eval", "retrieval", "--model", "nope"]).exit_code == 2
    assert run(app, ["eval", "retrieval", "--save", "--mode", "words"]).exit_code == 2

    class Broken(FakeEmbedder):
        def embed_documents(self, documents: Sequence[Document]) -> list[list[float]]:
            raise EmbedderError("Missing embedding model")

    monkeypatch.setattr(retrieval_cli, "_embedder", lambda _: nullcontext(Broken()))
    failed = run(app, ["eval", "retrieval"])
    assert failed.exit_code == 1
    assert "Missing embedding model" in failed.output
