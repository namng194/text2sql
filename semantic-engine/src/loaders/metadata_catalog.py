"""Metadata catalog — loads developer-provided table/column metadata from YAML files.

Provides rich descriptions, notes, casting hints, and virtual relationships
that enhance auto-introspected schema for better embeddings and LLM context.

Usage:
    catalog = MetadataCatalog("/path/to/metadata/")
    catalog.load()
    desc = catalog.get_table_description("csp_waf_access_log_v2")
    col_desc = catalog.get_column_description("csp_waf_access_log_v2", "status")
    rels = catalog.get_relationships()
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


class MetadataCatalog:
    """Loads and merges YAML metadata files from a directory.

    Expected YAML structure per file:
    ```yaml
    tables:
      <table_name>:
        description: "Human-written table description"
        notes:          # optional list of table-level notes
          - "Cast status with toUInt16(status)"
        columns:
          <column_name>:
            description: "Human-written column description"
            notes: "Optional casting/usage hint"    # str or list[str]

    relationships:    # optional, virtual FKs not in DB metadata
      - from_table: <table_a>
        from_column: <col_a>
        to_table: <table_b>
        to_column: <col_b>
        description: "What this join means"
    ```

    Multiple YAML files in the directory are merged. Last-write-wins for conflicts.
    """

    def __init__(self, metadata_dir: str | Path | None = None) -> None:
        self._dir = Path(metadata_dir) if metadata_dir else None
        self._tables: dict[str, dict[str, Any]] = {}
        self._relationships: list[dict[str, str]] = []

    @property
    def table_names(self) -> list[str]:
        return list(self._tables.keys())

    def load(self) -> None:
        """Load all *.yaml and *.yml files from the metadata directory."""
        if self._dir is None or not self._dir.is_dir():
            logger.info("No metadata directory configured — skipping catalog load")
            return

        files = sorted(self._dir.glob("*.yaml")) + sorted(self._dir.glob("*.yml"))
        if not files:
            logger.info("No YAML files found in %s", self._dir)
            return

        for filepath in files:
            self._load_file(filepath)

        logger.info(
            "MetadataCatalog loaded: %d tables, %d relationships from %d files",
            len(self._tables),
            len(self._relationships),
            len(files),
        )

    def _load_file(self, filepath: Path) -> None:
        try:
            with open(filepath, encoding="utf-8") as f:
                data = yaml.safe_load(f)
        except Exception as e:
            logger.warning("Failed to parse %s: %s", filepath, e)
            return

        if not isinstance(data, dict):
            logger.warning("Skipping %s: root is not a mapping", filepath)
            return

        # Merge tables
        for table_name, table_info in data.get("tables", {}).items():
            if not isinstance(table_info, dict):
                continue
            self._tables[table_name] = table_info

        # Merge relationships
        for rel in data.get("relationships", []):
            if isinstance(rel, dict) and "from_table" in rel and "to_table" in rel:
                self._relationships.append(rel)

    def has_table(self, table_name: str) -> bool:
        return table_name in self._tables

    def is_excluded(self, table_name: str) -> bool:
        """Check if a table should be excluded from indexing.

        A table is excluded if:
        1. It's explicitly marked exclude: true, OR
        2. The catalog has tables defined but this table isn't in it
           (i.e. only catalog-known tables are included)
        """
        if not self._tables:
            # No catalog loaded → nothing is excluded
            return False
        info = self._tables.get(table_name)
        if info is None:
            # Table not in catalog → excluded (only known tables are included)
            return True
        return bool(info.get("exclude", False))

    @property
    def excluded_tables(self) -> list[str]:
        """All table names explicitly marked exclude: true."""
        return [t for t, info in self._tables.items() if info.get("exclude")]

    @property
    def included_tables(self) -> list[str]:
        """All table names that are NOT excluded."""
        return [t for t in self._tables if not self._tables[t].get("exclude")]

    def get_table_description(self, table_name: str) -> str | None:
        """Get developer-written table description, including notes."""
        info = self._tables.get(table_name)
        if not info:
            return None

        parts = []
        desc = info.get("description", "")
        if desc:
            parts.append(desc)

        notes = info.get("notes", [])
        if isinstance(notes, str):
            notes = [notes]
        for note in notes:
            parts.append(f"Note: {note}")

        return " ".join(parts) if parts else None

    def get_column_description(self, table_name: str, column_name: str) -> str | None:
        """Get developer-written column description with notes."""
        info = self._tables.get(table_name, {})
        columns = info.get("columns", {})
        col_info = columns.get(column_name)
        if not col_info:
            return None

        if isinstance(col_info, str):
            return col_info

        parts = []
        desc = col_info.get("description", "")
        if desc:
            parts.append(desc)

        notes = col_info.get("notes", [])
        if isinstance(notes, str):
            notes = [notes]
        for note in notes:
            parts.append(f"({note})")

        return " ".join(parts) if parts else None

    def get_column_info(self, table_name: str, column_name: str) -> dict[str, Any] | None:
        """Get full column metadata dict (description, notes, etc.)."""
        info = self._tables.get(table_name, {})
        columns = info.get("columns", {})
        col = columns.get(column_name)
        if col is None:
            return None
        if isinstance(col, str):
            return {"description": col}
        return col

    def get_relationships(self) -> list[dict[str, str]]:
        """Get all virtual relationships defined in metadata."""
        return list(self._relationships)

    def get_table_notes(self, table_name: str) -> list[str]:
        """Get table-level notes (casting hints, caveats, etc.)."""
        info = self._tables.get(table_name, {})
        notes = info.get("notes", [])
        if isinstance(notes, str):
            return [notes]
        return list(notes)
