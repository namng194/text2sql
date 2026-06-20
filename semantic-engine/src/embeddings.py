"""OpenAI-compatible embedding client."""

from __future__ import annotations

import logging

from langchain_openai import OpenAIEmbeddings

logger = logging.getLogger(__name__)

_CHARS_PER_TOKEN = 1.8


class EmbeddingClient:
    """Wraps langchain_openai.OpenAIEmbeddings for document and query embedding."""

    def __init__(self, api_base: str, api_key: str, model: str, max_tokens: int = 512) -> None:
        self._embeddings = OpenAIEmbeddings(
            openai_api_base=api_base,
            openai_api_key=api_key,
            model=model,
            check_embedding_ctx_length=False,
        )
        self._max_chars = int(max_tokens * _CHARS_PER_TOKEN)
        self._dimension: int | None = None

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            raise RuntimeError("Embedding dimension unknown — call embed_documents first")
        return self._dimension

    def _truncate(self, text: str) -> str:
        if len(text) <= self._max_chars:
            return text
        return text[:self._max_chars]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed multiple documents. Truncates to max_tokens before sending."""
        if not texts:
            return []
        truncated = [self._truncate(t) for t in texts]
        vectors = self._embeddings.embed_documents(truncated)
        if vectors and self._dimension is None:
            self._dimension = len(vectors[0])
            logger.info("Embedding dimension detected: %d", self._dimension)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string. Truncates to max_tokens before sending."""
        vector = self._embeddings.embed_query(self._truncate(text))
        if self._dimension is None:
            self._dimension = len(vector)
        return vector
