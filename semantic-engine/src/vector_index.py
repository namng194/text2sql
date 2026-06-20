"""In-memory vector index using numpy cosine similarity."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class SearchResult:
    """A single search result with score and metadata."""

    id: str
    score: float
    metadata: dict = field(default_factory=dict)


class VectorIndex:
    """Simple in-memory vector store with cosine similarity search."""

    def __init__(self) -> None:
        self._ids: list[str] = []
        self._metadata: list[dict] = []
        self._vectors: list[np.ndarray] = []
        self._matrix: np.ndarray | None = None

    @property
    def size(self) -> int:
        return len(self._ids)

    def add(self, id: str, embedding: list[float], metadata: dict | None = None) -> None:
        self._ids.append(id)
        self._metadata.append(metadata or {})
        self._vectors.append(np.array(embedding, dtype=np.float32))
        self._matrix = None  # invalidate cached matrix

    def search(self, query_embedding: list[float], top_k: int = 3) -> list[SearchResult]:
        """Find top_k most similar items by cosine similarity."""
        if not self._vectors:
            return []

        if self._matrix is None:
            self._matrix = np.vstack(self._vectors)

        query = np.array(query_embedding, dtype=np.float32)

        # Cosine similarity: dot(a, b) / (||a|| * ||b||)
        query_norm = np.linalg.norm(query)
        if query_norm == 0:
            return []

        norms = np.linalg.norm(self._matrix, axis=1)
        # Avoid division by zero
        norms = np.where(norms == 0, 1e-10, norms)
        similarities = self._matrix @ query / (norms * query_norm)

        top_k = min(top_k, len(self._ids))
        top_indices = np.argsort(similarities)[-top_k:][::-1]

        results: list[SearchResult] = []
        for idx in top_indices:
            results.append(
                SearchResult(
                    id=self._ids[idx],
                    score=float(similarities[idx]),
                    metadata=self._metadata[idx],
                )
            )
        return results

    def clear(self) -> None:
        self._ids.clear()
        self._metadata.clear()
        self._vectors.clear()
        self._matrix = None
