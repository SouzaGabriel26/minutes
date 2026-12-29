"""Finds the chunks that answer a question: by meaning, by exact words, or both."""

from collections.abc import Sequence
from dataclasses import replace

from minutes.domain.search import SearchFilter, SearchHit, SearchMode
from minutes.ports.embedder import Embedder
from minutes.ports.search_index import SearchIndex

DEFAULT_LIMIT = 10
DEFAULT_MODE = SearchMode.HYBRID
# How many chunks each ranking brings to the joined one: a chunk that is far down in
# one can still win if the other has it near the top.
CANDIDATES = 50
# Reciprocal rank fusion's constant: the lower it is, the more the first places count. The
# usual 60 is for joining long rankings. Here it let a chunk halfway down both rankings pass
# one that is first by meaning and absent by words, as when the question is in Portuguese
# and the meeting in English. Chosen with `minutes eval retrieval`.
RRF_K = 5

EVERYTHING = SearchFilter()


def search(
    index: SearchIndex,
    embedder: Embedder,
    text: str,
    where: SearchFilter = EVERYTHING,
    mode: SearchMode = DEFAULT_MODE,
    limit: int = DEFAULT_LIMIT,
) -> list[SearchHit]:
    """Best first. A blank question finds nothing. Raises `EmbedderError`, except by
    words, which needs no model."""
    if limit < 1:
        raise ValueError(f"limit must be at least 1, not {limit}")
    if not text.strip():
        return []
    if mode is SearchMode.WORDS:
        return index.matching(text, limit, where)
    vector = embedder.embed_query(text)
    if mode is SearchMode.VECTOR:
        return index.nearest(vector, limit, where)
    candidates = max(limit, CANDIDATES)
    rankings = (index.nearest(vector, candidates, where), index.matching(text, candidates, where))
    return join_rankings(rankings)[:limit]


def join_rankings(rankings: Sequence[Sequence[SearchHit]]) -> list[SearchHit]:
    """Reciprocal rank fusion: only the places count, since a cosine and a bm25 score
    are not on the same scale. On a tie, the first ranking's order stays."""
    hits: dict[tuple[str, int], SearchHit] = {}
    scores: dict[tuple[str, int], float] = {}
    for ranking in rankings:
        for place, hit in enumerate(ranking, 1):
            key = (hit.chunk.meeting_id, hit.position)
            hits.setdefault(key, hit)
            scores[key] = scores.get(key, 0.0) + 1 / (RRF_K + place)
    return [replace(hits[k], score=scores[k]) for k in sorted(hits, key=lambda k: -scores[k])]
