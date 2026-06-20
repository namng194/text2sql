"""Unit tests for semantic-engine GraphLoader."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.graph_loader import GraphLoader
from src.models import ColumnNode, ForeignKey, SchemaGraph, TableNode


class TestGraphLoader:
    def _make_loader(self):
        with patch("src.graph_loader.FalkorDB") as mock_db:
            mock_graph = MagicMock()
            mock_db.return_value.select_graph.return_value = mock_graph

            embeddings = MagicMock()
            embeddings.embed_documents.return_value = [[0.1] * 768]

            loader = GraphLoader(host="localhost", port=6379, graph_name="test", embeddings=embeddings)
            return loader, mock_graph, embeddings

    def test_load_creates_indices(self):
        loader, mock_graph, embeddings = self._make_loader()
        schema = SchemaGraph()
        table = TableNode(
            name="alerts",
            description="alerts table",
            columns=[ColumnNode(name="id", data_type="INT", description="id", table_name="alerts")],
        )
        schema.add_table(table)
        embeddings.embed_documents.return_value = [[0.1] * 768]

        loader.load(schema)

        calls = [str(c) for c in mock_graph.query.call_args_list]
        index_calls = [c for c in calls if "VECTOR INDEX" in c]
        assert len(index_calls) >= 2

    def test_load_creates_table_nodes(self):
        loader, mock_graph, embeddings = self._make_loader()
        schema = SchemaGraph()
        table = TableNode(
            name="users",
            description="user directory",
            columns=[],
        )
        schema.add_table(table)
        embeddings.embed_documents.return_value = [[0.5] * 768]

        loader.load(schema)

        create_calls = [c for c in mock_graph.query.call_args_list if "CREATE (:Table" in str(c)]
        assert len(create_calls) == 1

    def test_find_tables_by_vector(self):
        loader, mock_graph, _ = self._make_loader()
        mock_graph.query.return_value.result_set = [
            ["auth_logs", "authentication events", 0.95],
            ["alerts", "SIEM alerts", 0.80],
        ]
        results = loader.find_tables_by_vector([0.1] * 768, top_k=2)
        assert len(results) == 2
        assert results[0]["name"] == "auth_logs"
        assert results[0]["score"] == 0.95

    def test_find_columns_by_vector(self):
        loader, mock_graph, _ = self._make_loader()
        mock_graph.query.return_value.result_set = [
            ["auth_logs", "status", 0.9],
        ]
        results = loader.find_columns_by_vector([0.1] * 768, top_k=3)
        assert len(results) == 1
        assert results[0]["table_name"] == "auth_logs"
        assert results[0]["col_name"] == "status"

    def test_find_connected_tables(self):
        loader, mock_graph, _ = self._make_loader()
        mock_graph.query.return_value.result_set = [["users"], ["assets"]]
        results = loader.find_connected_tables(["auth_logs"])
        assert results == ["users", "assets"]

    def test_find_connected_tables_empty_input(self):
        loader, mock_graph, _ = self._make_loader()
        results = loader.find_connected_tables([])
        assert results == []

    def test_get_all_table_names(self):
        loader, mock_graph, _ = self._make_loader()
        mock_graph.query.return_value.result_set = [["auth_logs"], ["users"], ["alerts"]]
        names = loader.get_all_table_names()
        assert names == ["auth_logs", "users", "alerts"]
