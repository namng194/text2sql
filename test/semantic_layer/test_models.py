"""Unit tests for semantic-engine data models."""

from __future__ import annotations

from src.models import ColumnNode, ForeignKey, SchemaGraph, TableNode


class TestSchemaGraph:
    def test_add_table(self, sample_schema_graph):
        assert "auth_logs" in sample_schema_graph.tables
        assert "users" in sample_schema_graph.tables
        assert "alerts" in sample_schema_graph.tables

    def test_adjacency_bidirectional(self, sample_schema_graph):
        # auth_logs → users (via FK)
        assert "users" in sample_schema_graph.adjacency["auth_logs"]
        assert "auth_logs" in sample_schema_graph.adjacency["users"]

    def test_adjacency_alerts_users(self, sample_schema_graph):
        # alerts → users (via FK on user_name)
        assert "users" in sample_schema_graph.adjacency["alerts"]
        assert "alerts" in sample_schema_graph.adjacency["users"]

    def test_get_neighbors_two_hops(self, sample_schema_graph):
        neighbors = sample_schema_graph.get_neighbors("auth_logs", max_hops=2)
        assert "users" in neighbors
        assert "auth_logs" not in neighbors

    def test_get_neighbors_three_hops(self, sample_schema_graph):
        neighbors = sample_schema_graph.get_neighbors("auth_logs", max_hops=3)
        assert "users" in neighbors
        assert "alerts" in neighbors

    def test_get_neighbors_nonexistent_table(self):
        graph = SchemaGraph()
        neighbors = graph.get_neighbors("nonexistent", max_hops=1)
        assert neighbors == set()

    def test_empty_graph(self):
        graph = SchemaGraph()
        assert graph.tables == {}
        assert graph.adjacency == {}


class TestTableNode:
    def test_table_with_columns_and_fks(self):
        table = TableNode(
            name="test_table",
            description="test",
            columns=[ColumnNode(name="id", data_type="INT", description="id", table_name="test_table")],
            foreign_keys=[ForeignKey(column="ref_id", references_table="other", references_column="id")],
        )
        assert table.name == "test_table"
        assert len(table.columns) == 1
        assert len(table.foreign_keys) == 1
        assert table.foreign_keys[0].references_table == "other"


class TestForeignKey:
    def test_fk_fields(self):
        fk = ForeignKey(column="user_id", references_table="users", references_column="id")
        assert fk.column == "user_id"
        assert fk.references_table == "users"
        assert fk.references_column == "id"
