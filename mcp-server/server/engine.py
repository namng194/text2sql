"""Trino query engine — connects to Trino and executes SQL / introspects schema."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import create_engine, inspect, text
import sqlglot
from sqlglot import exp

logger = logging.getLogger(__name__)

# Max distinct values to consider a column as "enum-like"
_ENUM_CARDINALITY_THRESHOLD = 20
# Only introspect VARCHAR/TEXT columns for enum values
_ENUM_ELIGIBLE_TYPES = {"VARCHAR", "TEXT", "CHAR"}


@dataclass(frozen=True)
class QueryResult:
    sql: str
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    @property
    def success(self) -> bool:
        return self.error is None


class TrinoEngine:
    """Trino query engine via SQLAlchemy."""

    def __init__(self, uri: str) -> None:
        self._engine = create_engine(uri)
        logger.info("TrinoEngine connected to %s", uri)

    def execute(self, sql: str, max_rows: int = 100) -> QueryResult:
        try:
            clean_sql = sql.strip().rstrip(";")
            with self._engine.connect() as conn:
                result = conn.execute(text(clean_sql))
                columns = list(result.keys())
                rows = [dict(row._mapping) for row in result.fetchmany(max_rows)]
                logger.info("Query executed: %d rows returned", len(rows))
                return QueryResult(sql=clean_sql, columns=columns, rows=rows)
        except Exception as e:
            logger.error("Query failed: %s", e)
            return QueryResult(sql=sql.strip().rstrip(";"), error=str(e))

    def get_schema(self) -> str:
        try:
            inspector = inspect(self._engine)
            tables = inspector.get_table_names()
            parts: list[str] = []
            for table in tables:
                columns = inspector.get_columns(table)
                col_defs = []
                for c in columns:
                    col_def = f"{c['name']} ({c['type']})"
                    if self._is_enum_eligible(c):
                        try:
                            values = self._get_distinct_values(table, c["name"])
                            if values and len(values) <= _ENUM_CARDINALITY_THRESHOLD:
                                col_def += f" [values: {', '.join(values)}]"
                        except Exception:
                            pass
                    col_defs.append(col_def)
                parts.append(f"Table '{table}': {', '.join(col_defs)}")

            # Add VARBINARY usage hint if any VARBINARY columns exist
            has_varbinary = any(
                "VARBINARY" in str(c.get("type", "")).upper()
                for table in tables
                for c in inspector.get_columns(table)
            )
            if has_varbinary:
                parts.insert(0, "NOTE: VARBINARY columns contain UTF-8 encoded strings. "
                    "Use FROM_UTF8(column) to read them as VARCHAR. "
                    "Do NOT use CAST(column AS VARCHAR) — it will fail with TYPE_MISMATCH. "
                    "For filtering: WHERE FROM_UTF8(column) = 'value'. "
                    "For grouping: GROUP BY FROM_UTF8(column).")

            return "\n".join(parts)
        except Exception as e:
            logger.error("Schema introspection failed: %s", e)
            return "Error: could not introspect schema"

    @staticmethod
    def _is_enum_eligible(column: dict) -> bool:
        """Check if a column type is eligible for enum value introspection."""
        type_str = str(column.get("type", "")).upper()
        return any(t in type_str for t in _ENUM_ELIGIBLE_TYPES)

    def _get_distinct_values(self, table: str, column: str) -> list[str]:
        """Fetch distinct values. Returns at most _ENUM_CARDINALITY_THRESHOLD + 1 to detect overflow."""
        limit = _ENUM_CARDINALITY_THRESHOLD + 1
        with self._engine.connect() as conn:
            result = conn.execute(
                text(f"SELECT DISTINCT \"{column}\" FROM \"{table}\" WHERE \"{column}\" IS NOT NULL LIMIT {limit}")
            )
            return [str(row[0]) for row in result]


class TrinoSQLParser:
    """Validates and transpiles SQL to Trino dialect using sqlglot.

    Handles ANY source dialect (MySQL, PostgreSQL, ClickHouse, etc.) and
    transpiles it to valid Trino SQL automatically — no manual regex rules needed.
    Also enforces security: only DML (SELECT) statements are allowed.
    """

    _ALLOWED_STATEMENT_TYPES = (exp.Select, exp.Insert, exp.Update, exp.Delete, exp.Union, exp.Intersect, exp.Except)

    # Source dialects to try in order — covers most LLM-generated SQL styles
    _SOURCE_DIALECTS = [None, "mysql", "clickhouse", "postgres"]

    @staticmethod
    def parse(sql: str) -> str:
        """Transpile SQL to Trino dialect. Returns formatted Trino SQL or raises ValueError."""
        sql = sql.strip()
        if not sql:
            raise ValueError("Empty SQL query.")

        # Strip trailing semicolons (Trino rejects them)
        sql = sql.rstrip(";").strip()
        if not sql:
            raise ValueError("Empty SQL query.")

        # Try each source dialect — pick the first that parses successfully
        last_error = None
        for dialect in TrinoSQLParser._SOURCE_DIALECTS:
            try:
                expressions = sqlglot.parse(sql, read=dialect, error_level=sqlglot.ErrorLevel.RAISE)
                if not expressions:
                    continue

                # Validate: only allow DML statements
                for expression in expressions:
                    if not isinstance(expression, TrinoSQLParser._ALLOWED_STATEMENT_TYPES):
                        stmt_type = type(expression).__name__
                        raise ValueError(
                            f"Only SELECT/INSERT/UPDATE/DELETE statements are allowed. Got: {stmt_type}"
                        )

                # Transpile to Trino dialect
                transpiled_parts = []
                for expression in expressions:
                    transpiled = expression.sql(dialect="trino", pretty=True)
                    transpiled_parts.append(transpiled)

                return "\n".join(transpiled_parts)

            except ValueError:
                raise
            except sqlglot.errors.ParseError as e:
                last_error = e
                continue

        raise ValueError(f"SQL syntax error: {last_error}")
