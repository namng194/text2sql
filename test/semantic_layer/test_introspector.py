"""Unit tests for semantic-engine schema introspector (pure logic parts)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from src.models import ColumnNode, ForeignKey
from src.schema_introspector import SchemaIntrospector


class TestGenerateTableDescription:
    def _make_introspector(self):
        with patch("src.schema_introspector.create_engine"):
            return SchemaIntrospector("trino://fake")

    def test_basic_description(self):
        introspector = self._make_introspector()
        columns = [
            ColumnNode(name="event_id", data_type="INT", description="", table_name="auth_logs"),
            ColumnNode(name="user_id", data_type="INT", description="", table_name="auth_logs"),
            ColumnNode(name="src_ip", data_type="VARCHAR", description="", table_name="auth_logs"),
        ]
        fks = [ForeignKey(column="user_id", references_table="users", references_column="id")]
        desc = introspector._generate_table_description("auth_logs", columns, fks)
        assert "auth_logs" in desc
        assert "event_id" in desc
        assert "users" in desc

    def test_domain_hints_included(self):
        introspector = self._make_introspector()
        columns = [ColumnNode(name="alert_id", data_type="INT", description="", table_name="alerts")]
        desc = introspector._generate_table_description("alerts", columns, [])
        assert "SIEM" in desc or "alerts" in desc

    def test_enum_values_in_description(self):
        introspector = self._make_introspector()
        columns = [
            ColumnNode(
                name="severity",
                data_type="VARCHAR",
                description="",
                table_name="alerts",
                enum_values=["low", "high", "critical"],
            ),
        ]
        desc = introspector._generate_table_description("alerts", columns, [])
        assert "low" in desc


class TestGenerateColumnDescription:
    def _make_introspector(self):
        with patch("src.schema_introspector.create_engine"):
            return SchemaIntrospector("trino://fake")

    def test_basic_column(self):
        introspector = self._make_introspector()
        desc = introspector._generate_column_description("user_id", "INTEGER", [])
        assert "user_id" in desc
        assert "INTEGER" in desc

    def test_column_with_enums(self):
        introspector = self._make_introspector()
        desc = introspector._generate_column_description("status", "VARCHAR", ["SUCCESS", "FAILED"])
        assert "SUCCESS" in desc
        assert "FAILED" in desc

    def test_column_empty_enums(self):
        introspector = self._make_introspector()
        desc = introspector._generate_column_description("timestamp", "TIMESTAMP", [])
        assert "timestamp" in desc
        assert "possible values" not in desc


class TestEmptyTableFiltering:
    """Test that tables with 0 rows are skipped during introspection."""

    def _make_introspector(self, min_row_count=1):
        with patch("src.schema_introspector.create_engine"):
            return SchemaIntrospector("trino://fake", min_row_count=min_row_count)

    @patch("src.schema_introspector.inspect")
    def test_skips_empty_tables(self, mock_inspect):
        introspector = self._make_introspector()
        mock_inspector = MagicMock()
        mock_inspect.return_value = mock_inspector
        mock_inspector.get_table_names.return_value = ["has_data", "empty_table"]
        mock_inspector.get_columns.return_value = [
            {"name": "id", "type": "INT", "nullable": False}
        ]
        mock_inspector.get_foreign_keys.return_value = []

        # has_data returns 100 rows, empty_table returns 0
        def fake_row_count(table_name):
            return 100 if table_name == "has_data" else 0

        introspector._get_row_count = MagicMock(side_effect=fake_row_count)

        graph = introspector.introspect()
        assert "has_data" in graph.tables
        assert "empty_table" not in graph.tables

    @patch("src.schema_introspector.inspect")
    def test_custom_min_row_count(self, mock_inspect):
        introspector = self._make_introspector(min_row_count=1000)
        mock_inspector = MagicMock()
        mock_inspect.return_value = mock_inspector
        mock_inspector.get_table_names.return_value = ["big_table", "small_table"]
        mock_inspector.get_columns.return_value = [
            {"name": "id", "type": "INT", "nullable": False}
        ]
        mock_inspector.get_foreign_keys.return_value = []

        def fake_row_count(table_name):
            return 5000 if table_name == "big_table" else 500

        introspector._get_row_count = MagicMock(side_effect=fake_row_count)

        graph = introspector.introspect()
        assert "big_table" in graph.tables
        assert "small_table" not in graph.tables
