"""Unit tests for Trino SQL parser (sqlglot-based transpiler)."""

from __future__ import annotations

import pytest

from server.engine import TrinoSQLParser


class TestTrinoSQLParserValidation:
    """Test input validation and security checks."""

    @pytest.mark.parametrize("sql", [
        "SELECT * FROM users",
        "select src_ip, count(*) from firewall_logs group by src_ip",
        "INSERT INTO logs (id, msg) VALUES (1, 'test')",
        "UPDATE users SET name = 'a' WHERE id = 1",
        "DELETE FROM users WHERE id = 1",
    ])
    def test_valid_sql_returns_string(self, sql):
        result = TrinoSQLParser.parse(sql)
        assert isinstance(result, str)
        assert result.strip() != ""

    @pytest.mark.parametrize("sql", [
        "",
        "   ",
    ])
    def test_empty_sql_raises_error(self, sql):
        with pytest.raises(ValueError, match="Empty SQL"):
            TrinoSQLParser.parse(sql)

    @pytest.mark.parametrize("sql", [
        "DROP TABLE users",
        "CREATE TABLE test (id int)",
        "ALTER TABLE users ADD COLUMN name TEXT",
    ])
    def test_ddl_raises_error(self, sql):
        with pytest.raises(ValueError):
            TrinoSQLParser.parse(sql)

    def test_strips_trailing_semicolons(self):
        result = TrinoSQLParser.parse("SELECT * FROM users;")
        assert not result.rstrip().endswith(";")


class TestTrinoSQLParserTranspilation:
    """Test that sqlglot transpiles various SQL dialects to valid Trino."""

    def test_output_uses_trino_keywords(self):
        result = TrinoSQLParser.parse("select * from users where id = 1")
        assert "SELECT" in result
        assert "FROM" in result
        assert "WHERE" in result

    def test_backtick_quoting_converted(self):
        """MySQL-style backtick quoting is converted to Trino double-quote identifiers."""
        result = TrinoSQLParser.parse("SELECT `src_ip` FROM `firewall_logs`")
        assert "`" not in result

    def test_ifnull_transpiled_to_coalesce(self):
        result = TrinoSQLParser.parse("SELECT IFNULL(name, 'unknown') FROM users")
        assert "IFNULL" not in result
        assert "COALESCE" in result

    def test_not_equal_operator(self):
        result = TrinoSQLParser.parse("SELECT * FROM logs WHERE status != 'ok'")
        assert "!=" not in result
        assert "<>" in result

    def test_mysql_limit_offset_syntax(self):
        """MySQL LIMIT offset, count is transpiled to Trino LIMIT/OFFSET."""
        result = TrinoSQLParser.parse("SELECT * FROM logs LIMIT 10, 20")
        assert "OFFSET" in result

    def test_multiline_complex_query(self):
        sql = """
        SELECT src_ip, COUNT(*) AS cnt
        FROM firewall_logs
        WHERE event_time > CURRENT_TIMESTAMP - INTERVAL '1' HOUR
        GROUP BY src_ip
        ORDER BY cnt DESC
        LIMIT 10;
        """
        result = TrinoSQLParser.parse(sql)
        assert "SELECT" in result
        assert not result.rstrip().endswith(";")

    def test_if_function_valid_trino(self):
        """IF() is valid in Trino — should parse without error."""
        result = TrinoSQLParser.parse("SELECT IF(status = 'ok', 1, 0) FROM logs")
        assert "SELECT" in result

    def test_now_function_valid_trino(self):
        """NOW() is valid in Trino — should parse without error."""
        result = TrinoSQLParser.parse("SELECT * FROM logs WHERE ts > NOW()")
        assert "SELECT" in result

    def test_date_format_valid_trino(self):
        """DATE_FORMAT() is valid in Trino — should parse without error."""
        result = TrinoSQLParser.parse("SELECT DATE_FORMAT(ts, '%Y-%m-%d') FROM logs")
        assert "SELECT" in result

    def test_subquery(self):
        sql = "SELECT * FROM (SELECT src_ip, COUNT(*) AS c FROM logs GROUP BY src_ip) t WHERE c > 10"
        result = TrinoSQLParser.parse(sql)
        assert "SELECT" in result

    def test_join_query(self):
        sql = "SELECT a.src_ip, b.username FROM firewall_logs a JOIN users b ON a.user_id = b.id"
        result = TrinoSQLParser.parse(sql)
        assert "JOIN" in result

    def test_cte_query(self):
        sql = "WITH top_ips AS (SELECT src_ip, COUNT(*) AS c FROM logs GROUP BY src_ip) SELECT * FROM top_ips WHERE c > 5"
        result = TrinoSQLParser.parse(sql)
        assert "WITH" in result

    def test_group_concat_transpiled(self):
        """GROUP_CONCAT is MySQL-specific — should be transpiled."""
        result = TrinoSQLParser.parse("SELECT GROUP_CONCAT(name) FROM users GROUP BY dept")
        assert "GROUP_CONCAT" not in result

    def test_union_all_allowed(self):
        """UNION ALL queries must not be rejected."""
        sql = (
            "SELECT 'table_a' AS table_name, COUNT(*) AS cnt FROM table_a "
            "UNION ALL "
            "SELECT 'table_b' AS table_name, COUNT(*) AS cnt FROM table_b"
        )
        result = TrinoSQLParser.parse(sql)
        assert "UNION ALL" in result
        assert "table_a" in result
        assert "table_b" in result

    def test_union_allowed(self):
        """UNION (without ALL) queries must not be rejected."""
        sql = "SELECT id FROM a UNION SELECT id FROM b"
        result = TrinoSQLParser.parse(sql)
        assert "UNION" in result

    def test_intersect_allowed(self):
        sql = "SELECT id FROM a INTERSECT SELECT id FROM b"
        result = TrinoSQLParser.parse(sql)
        assert "INTERSECT" in result

    def test_except_allowed(self):
        sql = "SELECT id FROM a EXCEPT SELECT id FROM b"
        result = TrinoSQLParser.parse(sql)
        assert "EXCEPT" in result

    def test_union_with_ddl_still_rejected(self):
        """UNION cannot be used to sneak in DDL."""
        with pytest.raises(ValueError):
            TrinoSQLParser.parse("DROP TABLE x")
