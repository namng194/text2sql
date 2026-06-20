"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class AppConfig:
    trino_uri: str
    openai_api_base: str
    openai_api_key: str
    embedding_model: str
    embedding_max_tokens: int
    falkordb_host: str
    falkordb_port: int
    graph_name: str
    port: int
    log_level: str
    min_row_count: int
    metadata_dir: str


def load_config() -> AppConfig:
    return AppConfig(
        trino_uri=os.getenv("TRINO_URI", "trino://soc_user@trino:8080/postgresql/public"),
        openai_api_base=os.getenv("OPENAI_API_BASE", "http://localhost:11434/v1"),
        openai_api_key=os.getenv("OPENAI_API_KEY", "no-key"),
        embedding_model=os.getenv("EMBEDDING_MODEL", "text-embedding-ada-002"),
        embedding_max_tokens=int(os.getenv("EMBEDDING_MAX_TOKENS", "512")),
        falkordb_host=os.getenv("FALKORDB_HOST", "falkordb"),
        falkordb_port=int(os.getenv("FALKORDB_PORT", "6379")),
        graph_name=os.getenv("GRAPH_NAME", "soc_schema"),
        port=int(os.getenv("SEMANTIC_PORT", "9100")),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        min_row_count=int(os.getenv("MIN_ROW_COUNT", "1")),
        metadata_dir=os.getenv("METADATA_DIR", "metadata"),
    )
