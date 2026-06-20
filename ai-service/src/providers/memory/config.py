"""Memory configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class MemoryConfig:
    """Configuration for the Graphiti memory layer."""

    enabled: bool
    falkordb_host: str
    falkordb_port: int
    graph_name: str
    openai_api_base: str
    openai_api_key: str
    embedding_model: str
    embedding_dim: int


def load_memory_config() -> MemoryConfig:
    """Load memory configuration from environment variables."""
    return MemoryConfig(
        enabled=os.getenv("MEMORY_ENABLED", "false").lower() in ("true", "1", "yes"),
        falkordb_host=os.getenv("FALKORDB_HOST", "falkordb"),
        falkordb_port=int(os.getenv("FALKORDB_PORT", "6379")),
        graph_name=os.getenv("MEMORY_GRAPH_NAME", "soc_memory"),
        openai_api_base=os.getenv("OPENAI_API_BASE", "http://localhost:11434/v1"),
        openai_api_key=os.getenv("OPENAI_API_KEY", "no-key"),
        embedding_model=os.getenv("MEMORY_EMBEDDING_MODEL", "dangvantuan/vietnamese-document-embedding"),
        embedding_dim=int(os.getenv("MEMORY_EMBEDDING_DIM", "768")),
    )
