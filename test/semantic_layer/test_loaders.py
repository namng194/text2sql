"""Tests for TrinoLoader and BaseLoader."""

import pytest
from unittest.mock import MagicMock, patch

from src.loaders.base_loader import BaseLoader
from src.loaders.trino_loader import TrinoLoader


class TestBaseLoaderLoad:
    """Test the load() method on BaseLoader via a concrete stub."""

    def _make_stub(self, entities, relationships=None, row_counts=None):
        """Create a concrete BaseLoader subclass with canned data."""

        class StubLoader(BaseLoader):
            def extract_tables_info(self):
                return entities

            def extract_relationships(self):
                return relationships or {}

            def get_row_count(self, table_name):
                return (row_counts or {}).get(table_name, 100)

            def extract_sample_values(self, table_name, column_name, sample_size=3):
                return []

        return StubLoader()

    def test_load_builds_schema_graph(self):
        entities = {
            "users": {
                "description": "Table users with columns: id, name",
                "columns": {
                    "id": {"type": "INTEGER", "nullable": False, "description": "id (INTEGER)", "sample_values": []},
                    "name": {"type": "VARCHAR", "nullable": True, "description": "name (VARCHAR)", "sample_values": ["alice"]},
                },
                "foreign_keys": [],
            }
        }
        loader = self._make_stub(entities)
        graph = loader.load(min_row_count=1)
        assert "users" in graph.tables
        assert len(graph.tables["users"].columns) == 2
        assert graph.tables["users"].columns[1].enum_values == ["alice"]

    def test_load_filters_empty_tables(self):
        entities = {
            "empty_table": {
                "description": "empty",
                "columns": {"id": {"type": "INTEGER", "nullable": False, "description": "id", "sample_values": []}},
                "foreign_keys": [],
            },
            "full_table": {
                "description": "full",
                "columns": {"id": {"type": "INTEGER", "nullable": False, "description": "id", "sample_values": []}},
                "foreign_keys": [],
            },
        }
        loader = self._make_stub(entities, row_counts={"empty_table": 0, "full_table": 500})
        graph = loader.load(min_row_count=1)
        assert "full_table" in graph.tables
        assert "empty_table" not in graph.tables

    def test_load_preserves_foreign_keys(self):
        entities = {
            "orders": {
                "description": "orders",
                "columns": {
                    "order_id": {"type": "INTEGER", "nullable": False, "description": "order_id", "sample_values": []},
                    "user_id": {"type": "INTEGER", "nullable": False, "description": "user_id", "sample_values": []},
                },
                "foreign_keys": [
                    {"column": "user_id", "referenced_table": "users", "referenced_column": "id"}
                ],
            }
        }
        loader = self._make_stub(entities)
        graph = loader.load()
        fks = graph.tables["orders"].foreign_keys
        assert len(fks) == 1
        assert fks[0].references_table == "users"

    def test_load_custom_min_row_count(self):
        entities = {
            "small": {
                "description": "small",
                "columns": {"id": {"type": "INT", "description": "id", "sample_values": []}},
                "foreign_keys": [],
            }
        }
        loader = self._make_stub(entities, row_counts={"small": 50})
        graph = loader.load(min_row_count=100)
        assert "small" not in graph.tables

    def test_load_skips_excluded_tables(self):
        entities = {
            "source": {
                "description": "source",
                "columns": {"id": {"type": "INT", "description": "id", "sample_values": []}},
                "foreign_keys": [],
            },
            "aggregate": {
                "description": "aggregate",
                "columns": {"id": {"type": "INT", "description": "id", "sample_values": []}},
                "foreign_keys": [],
            },
        }

        class ExcludingLoader(BaseLoader):
            def extract_tables_info(self):
                return entities

            def extract_relationships(self):
                return {}

            def get_row_count(self, table_name):
                return 1000

            def extract_sample_values(self, table_name, column_name, sample_size=3):
                return []

            def get_excluded_tables(self):
                return {"aggregate"}

        loader = ExcludingLoader()
        graph = loader.load()
        assert "source" in graph.tables
        assert "aggregate" not in graph.tables


class TestTrinoLoaderDescriptions:
    """Test description-building static methods."""

    def test_column_description_basic(self):
        desc = TrinoLoader._build_column_description("user_id", "INTEGER", False, [])
        assert "user_id" in desc
        assert "INTEGER" in desc
        assert "NOT NULL" in desc

    def test_column_description_with_samples(self):
        desc = TrinoLoader._build_column_description("status", "VARCHAR", True, ["ACTIVE", "INACTIVE"])
        assert "sample: ACTIVE, INACTIVE" in desc
        assert "NOT NULL" not in desc

    def test_table_description_with_columns(self):
        columns = {
            "id": {"type": "INTEGER", "sample_values": [], "key": "NONE"},
            "name": {"type": "VARCHAR", "sample_values": ["alice", "bob"], "key": "NONE"},
        }
        desc = TrinoLoader._build_table_description("users", columns, [])
        assert "Table users" in desc
        assert "id(INTEGER)" in desc
        assert "name(VARCHAR)" in desc
        assert "alice" in desc

    def test_table_description_with_fks(self):
        columns = {
            "user_id": {"type": "INTEGER", "sample_values": [], "key": "FK"},
        }
        fks = [{"column": "user_id", "referenced_table": "users", "referenced_column": "id"}]
        desc = TrinoLoader._build_table_description("orders", columns, fks)
        assert "FK:" in desc
        assert "user_id→users.id" in desc


class TestTrinoLoaderExtraction:
    """Test TrinoLoader extract methods with mocked SQLAlchemy."""

    @patch("src.loaders.trino_loader.create_engine")
    @patch("src.loaders.trino_loader.inspect")
    def test_extract_tables_info(self, mock_inspect, mock_engine):
        mock_inspector = MagicMock()
        mock_inspect.return_value = mock_inspector
        mock_inspector.get_table_names.return_value = ["users"]
        mock_inspector.get_columns.return_value = [
            {"name": "id", "type": "INTEGER", "nullable": False},
            {"name": "name", "type": "VARCHAR", "nullable": True},
        ]
        mock_inspector.get_foreign_keys.return_value = []

        loader = TrinoLoader("trino://fake")

        # Mock extract_sample_values to avoid DB calls
        loader.extract_sample_values = MagicMock(return_value=[])

        entities = loader.extract_tables_info()
        assert "users" in entities
        assert "id" in entities["users"]["columns"]
        assert "name" in entities["users"]["columns"]

    @patch("src.loaders.trino_loader.create_engine")
    @patch("src.loaders.trino_loader.inspect")
    def test_extract_relationships(self, mock_inspect, mock_engine):
        mock_inspector = MagicMock()
        mock_inspect.return_value = mock_inspector
        mock_inspector.get_table_names.return_value = ["orders"]
        mock_inspector.get_foreign_keys.return_value = [
            {
                "referred_table": "users",
                "constrained_columns": ["user_id"],
                "referred_columns": ["id"],
            }
        ]

        loader = TrinoLoader("trino://fake")
        rels = loader.extract_relationships()
        assert len(rels) > 0
        rel_key = list(rels.keys())[0]
        assert rels[rel_key][0]["from"] == "orders"
        assert rels[rel_key][0]["to"] == "users"
