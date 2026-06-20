"""Unit tests for semantic-engine SchemaFinder."""

from __future__ import annotations

from unittest.mock import MagicMock

from src.finder import SchemaFinder
from src.models import ColumnNode, ForeignKey, TableNode


class TestSchemaFinder:
    def test_not_indexed_returns_empty(self, fake_embedding_client, mock_graph_loader):
        finder = SchemaFinder(mock_graph_loader, fake_embedding_client)
        result = finder.find_relevant_tables("show alerts")
        assert result == []

    def test_is_indexed_after_load(self, fake_embedding_client, mock_graph_loader, sample_schema_graph):
        finder = SchemaFinder(mock_graph_loader, fake_embedding_client)
        finder.index(sample_schema_graph)
        assert finder.is_indexed is True

    def test_find_relevant_tables(self, fake_embedding_client, mock_graph_loader, sample_schema_graph):
        finder = SchemaFinder(mock_graph_loader, fake_embedding_client)
        finder.index(sample_schema_graph)
        tables = finder.find_relevant_tables("failed SSH logins", top_k=3)
        table_names = [t.name for t in tables]
        assert "auth_logs" in table_names
        assert "users" in table_names

    def test_find_calls_vector_search(self, fake_embedding_client, mock_graph_loader, sample_schema_graph):
        finder = SchemaFinder(mock_graph_loader, fake_embedding_client)
        finder.index(sample_schema_graph)
        finder.find_relevant_tables("test query", top_k=2)
        mock_graph_loader.find_tables_by_vector.assert_called_once()
        mock_graph_loader.find_columns_by_vector.assert_called_once()
        mock_graph_loader.find_connected_tables.assert_called_once()


class TestFormatSchema:
    def test_format_basic_table(self, fake_embedding_client, mock_graph_loader):
        finder = SchemaFinder(mock_graph_loader, fake_embedding_client)
        tables = [
            TableNode(
                name="alerts",
                description="SIEM alerts",
                columns=[
                    ColumnNode(name="alert_id", data_type="INTEGER", description="alert_id", table_name="alerts"),
                    ColumnNode(
                        name="severity",
                        data_type="VARCHAR",
                        description="severity",
                        table_name="alerts",
                        enum_values=["low", "high", "critical"],
                    ),
                ],
            )
        ]
        result = finder.format_schema(tables)
        assert "Table 'alerts'" in result
        assert "alert_id (INTEGER)" in result
        assert "severity (VARCHAR)" in result
        assert "[sample values: low, high, critical]" in result

    def test_format_empty_list(self, fake_embedding_client, mock_graph_loader):
        finder = SchemaFinder(mock_graph_loader, fake_embedding_client)
        result = finder.format_schema([])
        assert result == ""
