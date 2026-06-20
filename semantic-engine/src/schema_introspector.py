"""Schema introspection via Trino/SQLAlchemy.

Extracts tables, columns, foreign keys, and enum-like values from the database.
"""

from __future__ import annotations

import logging

from sqlalchemy import create_engine, inspect, text

from src.models import ColumnNode, ForeignKey, SchemaGraph, TableNode

logger = logging.getLogger(__name__)

_ENUM_CARDINALITY_THRESHOLD = 20
_ENUM_ELIGIBLE_TYPES = {"VARCHAR", "TEXT", "CHAR"}
_MIN_ROW_COUNT = 1  # Minimum rows for a table to be indexed


class SchemaIntrospector:
    """Connects to Trino and extracts full schema metadata."""

    def __init__(self, trino_uri: str, min_row_count: int = _MIN_ROW_COUNT) -> None:
        self._engine = create_engine(trino_uri)
        self._min_row_count = min_row_count

    def introspect(self) -> SchemaGraph:
        """Extract the full schema into a SchemaGraph, skipping empty tables."""
        inspector = inspect(self._engine)
        tables = inspector.get_table_names()
        graph = SchemaGraph()

        # --- GET FQN PREFIX FROM TRINO ---
        try:
            with self._engine.connect() as conn:
                current_catalog = conn.execute(text("SELECT current_catalog")).scalar()
                current_schema = conn.execute(text("SELECT current_schema")).scalar()
            fqn_prefix = f"{current_catalog}.{current_schema}." if current_catalog and current_schema else ""
        except Exception:
            fqn_prefix = ""
        # ----------------------

        skipped = 0
        for table_name in tables:
            row_count = self._get_row_count(table_name)
            if row_count < self._min_row_count:
                logger.debug("Skipping empty table '%s' (rows=%d)", table_name, row_count)
                skipped += 1
                continue

            columns = self._extract_columns(inspector, table_name)
            foreign_keys = self._extract_foreign_keys(inspector, table_name)

            # --- UPDATE FQN FOR NODE AND RELATIONS ---
            fqn_table = f"{fqn_prefix}{table_name}"

            for col in columns:
                col.table_name = fqn_table  # Update parent table of column

            for fk in foreign_keys:
                if fqn_prefix and not fk.references_table.startswith(fqn_prefix):
                    fk.references_table = f"{fqn_prefix}{fk.references_table}"
            # ------------------------------------------

            description = self._generate_table_description(table_name, columns, foreign_keys)

            table_node = TableNode(
                name=fqn_table, # <--- STORE NODE NAME AS FQN
                description=description,
                columns=columns,
                foreign_keys=foreign_keys,
            )
            graph.add_table(table_node)

        logger.info(
            "Introspected %d tables from Trino (skipped %d empty tables)",
            len(graph.tables), skipped,
        )
        return graph

    def _get_row_count(self, table_name: str) -> int:
        """Get approximate row count for a table. Returns 0 on error."""
        try:
            with self._engine.connect() as conn:
                result = conn.execute(
                    text(f'SELECT COUNT(*) FROM "{table_name}" LIMIT 1')
                )
                return result.scalar() or 0
        except Exception as e:
            logger.debug("Cannot count rows for '%s': %s", table_name, e)
            return 0

    def _extract_columns(self, inspector, table_name: str) -> list[ColumnNode]:
        raw_columns = inspector.get_columns(table_name)
        columns: list[ColumnNode] = []

        for col in raw_columns:
            col_name = col["name"]
            col_type = str(col.get("type", "UNKNOWN"))
            nullable = col.get("nullable", True)
            enum_values = self._get_enum_values(table_name, col_name, col_type)
            description = self._generate_column_description(col_name, col_type, enum_values)
            columns.append(
                ColumnNode(
                    name=col_name,
                    data_type=col_type,
                    description=description,
                    table_name=table_name,
                    enum_values=enum_values,
                    nullable=nullable,
                )
            )

        return columns

    def _extract_foreign_keys(self, inspector, table_name: str) -> list[ForeignKey]:
        try:
            fks = inspector.get_foreign_keys(table_name)
        except Exception:
            fks = []

        result: list[ForeignKey] = []
        for fk in fks:
            ref_table = fk.get("referred_table", "")
            constrained_cols = fk.get("constrained_columns", [])
            referred_cols = fk.get("referred_columns", [])
            for src_col, ref_col in zip(constrained_cols, referred_cols):
                result.append(ForeignKey(column=src_col, references_table=ref_table, references_column=ref_col))

        return result

    def _get_enum_values(self, table_name: str, column_name: str, col_type: str) -> list[str]:
        type_upper = col_type.upper()
        if not any(t in type_upper for t in _ENUM_ELIGIBLE_TYPES):
            return []
        try:
            limit = _ENUM_CARDINALITY_THRESHOLD + 1
            with self._engine.connect() as conn:
                result = conn.execute(
                    text(
                        f'SELECT DISTINCT "{column_name}" FROM "{table_name}" '
                        f'WHERE "{column_name}" IS NOT NULL LIMIT {limit}'
                    )
                )
                values = [str(row[0]) for row in result]
                if len(values) > _ENUM_CARDINALITY_THRESHOLD:
                    return []
                return sorted(values)
        except Exception:
            return []

    def _generate_table_description(
        self, table_name: str, columns: list[ColumnNode], foreign_keys: list[ForeignKey]
    ) -> str:
        """Generate a rich description for vector embedding from schema metadata."""
        col_names = ", ".join(c.name for c in columns)
        enum_summary = ""
        for col in columns:
            if col.enum_values:
                enum_summary += f" {col.name} values: {', '.join(col.enum_values[:5])}."

        parts = [f"Table {table_name} with columns: {col_names}"]
        if foreign_keys:
            refs = ", ".join(f"{fk.column} → {fk.references_table}.{fk.references_column}" for fk in foreign_keys[:4])
            parts.append(f". Foreign keys: {refs}")
        if enum_summary:
            parts.append(f".{enum_summary}")

        return "".join(parts)

    def _generate_column_description(self, col_name: str, col_type: str, enum_values: list[str]) -> str:
        parts = [f"{col_name} ({col_type})"]
        if enum_values:
            parts.append(f" — possible values: {', '.join(enum_values[:8])}")
        return "".join(parts)
