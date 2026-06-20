"""Unit tests for mcp-server TrinoEngine."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from server.engine import QueryResult, TrinoEngine


class TestQueryResult:
    def test_success_when_no_error(self):
        result = QueryResult(sql="SELECT 1", columns=["1"], rows=[{"1": 1}])
        assert result.success is True

    def test_failure_when_error(self):
        result = QueryResult(sql="SELECT bad", error="syntax error")
        assert result.success is False

    def test_empty_result(self):
        result = QueryResult(sql="SELECT 1", columns=[], rows=[])
        assert result.success is True


class TestTrinoEngineExecute:
    @patch("server.engine.create_engine")
    def test_successful_query(self, mock_create_engine):
        mock_conn = MagicMock()
        mock_result = MagicMock()
        mock_result.keys.return_value = ["id", "name"]
        mock_row = MagicMock()
        mock_row._mapping = {"id": 1, "name": "test"}
        mock_result.fetchmany.return_value = [mock_row]
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.execute.return_value = mock_result
        mock_create_engine.return_value.connect.return_value = mock_conn

        engine = TrinoEngine("trino://fake")
        result = engine.execute("SELECT id, name FROM users")

        assert result.success
        assert result.columns == ["id", "name"]
        assert result.rows == [{"id": 1, "name": "test"}]

    @patch("server.engine.create_engine")
    def test_failed_query(self, mock_create_engine):
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.execute.side_effect = Exception("table not found")
        mock_create_engine.return_value.connect.return_value = mock_conn

        engine = TrinoEngine("trino://fake")
        result = engine.execute("SELECT * FROM nonexistent")

        assert not result.success
        assert "table not found" in result.error

    @patch("server.engine.create_engine")
    def test_strips_trailing_semicolon(self, mock_create_engine):
        mock_conn = MagicMock()
        mock_result = MagicMock()
        mock_result.keys.return_value = []
        mock_result.fetchmany.return_value = []
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.execute.return_value = mock_result
        mock_create_engine.return_value.connect.return_value = mock_conn

        engine = TrinoEngine("trino://fake")
        result = engine.execute("SELECT 1;")
        assert result.sql == "SELECT 1"


class TestIsEnumEligible:
    def test_varchar_is_eligible(self):
        assert TrinoEngine._is_enum_eligible({"type": "VARCHAR(50)"}) is True

    def test_text_is_eligible(self):
        assert TrinoEngine._is_enum_eligible({"type": "TEXT"}) is True

    def test_char_is_eligible(self):
        assert TrinoEngine._is_enum_eligible({"type": "CHAR(10)"}) is True

    def test_integer_not_eligible(self):
        assert TrinoEngine._is_enum_eligible({"type": "INTEGER"}) is False

    def test_timestamp_not_eligible(self):
        assert TrinoEngine._is_enum_eligible({"type": "TIMESTAMP"}) is False

    def test_empty_type(self):
        assert TrinoEngine._is_enum_eligible({"type": ""}) is False
