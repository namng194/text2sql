"""Shared test fixtures for the SOC Agentic Platform test suite."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest


@pytest.fixture
def fake_embedding_client():
    """Mock EmbeddingClient that returns deterministic 768-dim vectors."""
    client = MagicMock()
    client.embed_documents.side_effect = lambda texts: [[0.1] * 768 for _ in texts]
    client.embed_query.return_value = [0.1] * 768
    client._dimension = 768
    client.dimension = 768
    return client


@pytest.fixture
def mock_graph_loader():
    """Mock GraphLoader with pre-canned search results."""
    loader = MagicMock()
    loader.get_all_table_names.return_value = ["auth_logs", "users", "alerts"]
    loader.find_tables_by_vector.return_value = [
        {"name": "auth_logs", "description": "authentication events", "score": 0.9},
        {"name": "alerts", "description": "SIEM alerts", "score": 0.7},
    ]
    loader.find_columns_by_vector.return_value = [
        {"table_name": "auth_logs", "col_name": "status", "score": 0.85},
        {"table_name": "users", "col_name": "username", "score": 0.6},
    ]
    loader.find_connected_tables.return_value = ["users"]
    return loader
