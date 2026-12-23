"""Text to vectors: the port between search and an embedding model.

The only adapter runs a local model (`adapters/llama_server.py`); a cloud one would
implement the same protocol and need only a reindex. Questions and documents have
their own methods because embedding models are trained with a different prompt for each.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


class EmbedderError(RuntimeError):
    """The model is missing, did not start or did not answer."""


@dataclass(frozen=True, slots=True)
class Document:
    text: str
    title: str = ""


class Embedder(Protocol):
    @property
    def id(self) -> str:
        """Names the model and how it is prompted. Vectors from different ids cannot
        be compared, so an index made with another id is made again."""
        ...

    @property
    def dimensions(self) -> int: ...

    def embed_documents(self, documents: Sequence[Document]) -> list[list[float]]:
        """One vector per document, in order. Text over the model's limit is cut.
        Raises `EmbedderError`."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """Raises `EmbedderError`."""
        ...
