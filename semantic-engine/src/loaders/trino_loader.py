"""Trino loader — extracts schema from Trino (any catalog: ClickHouse, PostgreSQL, etc.).

Follows QueryWeaver's loader pattern adapted for Trino/SQLAlchemy.
Key features vs old SchemaIntrospector:
- Extracts sample values for ALL columns (not just enum-eligible)
- Produces richer column descriptions with sample data
- Structured entities/relationships output for graph loading
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import create_engine, inspect, text

from src.loaders.base_loader import BaseLoader
from src.loaders.metadata_catalog import MetadataCatalog

logger = logging.getLogger(__name__)

_SAMPLE_SIZE = 3
_ENUM_CARDINALITY_THRESHOLD = 20


class TrinoLoader(BaseLoader):
    """Loader for Trino-connected databases (ClickHouse, PostgreSQL, etc.)."""

    def __init__(self, trino_uri: str, catalog: MetadataCatalog | None = None) -> None:
        self._engine = create_engine(trino_uri)
        self._uri = trino_uri
        self._catalog = catalog or MetadataCatalog()
        # --- Addition: Get FQN prefix from Trino ---
        try:
            with self._engine.connect() as conn:
                current_catalog = conn.execute(text("SELECT current_catalog")).scalar()
                current_schema = conn.execute(text("SELECT current_schema")).scalar()
            if current_catalog and current_schema:
                self.fqn_prefix = f"{current_catalog}.{current_schema}."
            else:
                self.fqn_prefix = ""
        except Exception as e:
            logger.warning("Could not fetch catalog/schema from Trino: %s", e)
            self.fqn_prefix = ""
        # ------------------------------------------------
        logger.info("TrinoLoader connected to %s", trino_uri)

    def get_excluded_tables(self) -> set[str]:
        return set(self._catalog.excluded_tables)

    def get_row_count(self, table_name: str) -> int:
        try:
            with self._engine.connect() as conn:
                result = conn.execute(text(f'SELECT COUNT(*) FROM "{table_name}"'))
                return result.scalar() or 0
        except Exception as e:
            logger.debug("Cannot count rows for '%s': %s", table_name, e)
            return 0

    def extract_sample_values(
        self, table_name: str, column_name: str, sample_size: int = _SAMPLE_SIZE,
        col_type: str | None = None,
    ) -> list[str]:
        """Extract sample values for a column via Trino.

        For VARBINARY columns, uses FROM_UTF8() to get readable strings.
        Uses simple LIMIT (no DISTINCT) to avoid full table scans on large tables.
        """
        try:
            if col_type is None:
                inspector = inspect(self._engine)
                for c in inspector.get_columns(table_name):
                    if c["name"] == column_name:
                        col_type = str(c.get("type", "UNKNOWN")).upper()
                        break
                else:
                    col_type = "UNKNOWN"

            col_type_upper = col_type.upper()

            # VARBINARY needs FROM_UTF8
            if "VARBINARY" in col_type_upper:
                col_expr = f'FROM_UTF8("{column_name}")'
            else:
                col_expr = f'"{column_name}"'

            with self._engine.connect() as conn:
                # Use simple LIMIT instead of DISTINCT to avoid full table scans
                result = conn.execute(text(
                    f'SELECT {col_expr} FROM "{table_name}" '
                    f'WHERE "{column_name}" IS NOT NULL '
                    f'LIMIT {sample_size}'
                ))
                values = [str(row[0]) for row in result if row[0] is not None]
                return values[:sample_size]
        except Exception as e:
            logger.debug("Cannot sample '%s.%s': %s", table_name, column_name, e)
            return []

    def extract_tables_info(self) -> dict[str, dict[str, Any]]:
        """Extract table and column info from Trino, including sample values."""
        inspector = inspect(self._engine)
        tables = inspector.get_table_names()
        logger.info("Trino lists %d tables", len(tables))
        entities: dict[str, dict[str, Any]] = {}

        for table_name in tables:
            if self._catalog.is_excluded(table_name):
                continue

            raw_columns = inspector.get_columns(table_name)
            logger.info("Introspecting '%s' (%d cols)", table_name, len(raw_columns))
            columns_info: dict[str, dict[str, Any]] = {}
            col_descriptions: list[str] = []

            for col in raw_columns:
                col_name = col["name"]
                col_type = str(col.get("type", "UNKNOWN"))
                nullable = col.get("nullable", True)

                # Check if catalog already provides a rich description
                catalog_desc = self._catalog.get_column_description(table_name, col_name)

                # Skip expensive sampling when catalog already describes the column
                if catalog_desc:
                    sample_values = []
                else:
                    sample_values = self.extract_sample_values(table_name, col_name, col_type=col_type)

                description = self._build_column_description(
                    col_name, col_type, nullable, sample_values, catalog_desc
                )

                columns_info[col_name] = {
                    "type": col_type,
                    "nullable": nullable,
                    "key": "NONE",
                    "description": description,
                    "sample_values": sample_values,
                }
                col_descriptions.append(description)

            # Extract foreign keys from DB metadata
            foreign_keys = self._extract_foreign_keys(inspector, table_name)

            # Inject virtual FKs from metadata catalog
            for rel in self._catalog.get_relationships():
                if rel.get("from_table") == table_name:
                    virtual_fk = {
                        "column": rel.get("from_column", ""),
                        "referenced_table": rel["to_table"],
                        "referenced_column": rel.get("to_column", ""),
                    }
                    # Avoid duplicates
                    if virtual_fk not in foreign_keys:
                        foreign_keys.append(virtual_fk)

            # Mark FK columns
            for fk in foreign_keys:
                if fk["column"] in columns_info:
                    columns_info[fk["column"]]["key"] = "FOREIGN KEY"

            # Build table description — prefer developer metadata if available
            catalog_table_desc = self._catalog.get_table_description(table_name)
            table_description = self._build_table_description(
                table_name, columns_info, foreign_keys, catalog_table_desc
            )

            entities[table_name] = {
                "description": table_description,
                "columns": columns_info,
                "foreign_keys": foreign_keys,
                "col_descriptions": col_descriptions,
            }

        logger.info("Extracted %d tables from Trino", len(entities))
        return entities

    def extract_relationships(self) -> dict[str, list[dict[str, str]]]:
        """Extract all FK relationships from Trino + virtual FKs from metadata catalog."""
        inspector = inspect(self._engine)
        tables = inspector.get_table_names()
        relationships: dict[str, list[dict[str, str]]] = {}

        for table_name in tables:
            fks = self._extract_foreign_keys(inspector, table_name)
            for fk in fks:
                rel_name = f"{table_name}_{fk['column']}_fk"
                if rel_name not in relationships:
                    relationships[rel_name] = []
                relationships[rel_name].append({
                    "from": table_name,
                    "to": fk["referenced_table"],
                    "source_column": fk["column"],
                    "target_column": fk["referenced_column"],
                    "note": f"FK: {table_name}.{fk['column']} → {fk['referenced_table']}.{fk['referenced_column']}",
                })

        # Merge virtual relationships from metadata catalog
        for rel in self._catalog.get_relationships():
            rel_name = f"{rel['from_table']}_{rel.get('from_column', '')}_virtual"
            if rel_name not in relationships:
                relationships[rel_name] = []
            relationships[rel_name].append({
                "from": rel["from_table"],
                "to": rel["to_table"],
                "source_column": rel.get("from_column", ""),
                "target_column": rel.get("to_column", ""),
                "note": rel.get("description", f"Virtual FK: {rel['from_table']} → {rel['to_table']}"),
            })

        return relationships

    def _extract_foreign_keys(
        self, inspector, table_name: str
    ) -> list[dict[str, str]]:
        try:
            fks = inspector.get_foreign_keys(table_name)
        except Exception:
            return []

        result: list[dict[str, str]] = []
        for fk in fks:
            ref_table = fk.get("referred_table", "")
            constrained_cols = fk.get("constrained_columns", [])
            referred_cols = fk.get("referred_columns", [])
            for src_col, ref_col in zip(constrained_cols, referred_cols):
                result.append({
                    "column": src_col,
                    "referenced_table": ref_table,
                    "referenced_column": ref_col,
                })
        return result

    @staticmethod
    def _build_column_description(
        col_name: str,
        col_type: str,
        nullable: bool,
        sample_values: list[str],
        catalog_desc: str | None = None,
    ) -> str:
        """Build a rich column description for embedding quality.

        If developer metadata exists, it's prepended for richer context.
        Format: "[catalog desc] column_name (TYPE) — sample: val1, val2"
        """
        parts = []
        if catalog_desc:
            parts.append(catalog_desc)
        parts.append(f"{col_name} ({col_type})")
        if not nullable:
            parts.append("NOT NULL")
        if sample_values:
            parts.append(f"— sample: {', '.join(sample_values)}")
        return " ".join(parts)

    @staticmethod
    def _build_table_description(
        table_name: str,
        columns: dict[str, dict[str, Any]],
        foreign_keys: list[dict[str, str]],
        catalog_desc: str | None = None,
    ) -> str:
        """Build a rich table description for embedding quality.

        If developer metadata exists, it's prepended.
        Includes column names, types, FK info, and sample values.
        """
        col_summaries = []
        for col_name, col_info in columns.items():
            summary = f"{col_name}({col_info['type']})"
            if col_info.get("sample_values"):
                samples = ", ".join(col_info["sample_values"][:3])
                summary += f"[{samples}]"
            col_summaries.append(summary)

        parts = []
        if catalog_desc:
            parts.append(catalog_desc)
        parts.append(f"Table {table_name} with columns: {', '.join(col_summaries)}")

        if foreign_keys:
            refs = "; ".join(
                f"{fk['column']}→{fk['referenced_table']}.{fk['referenced_column']}"
                for fk in foreign_keys[:5]
            )
            parts.append(f"FK: {refs}")

        return ". ".join(parts)
