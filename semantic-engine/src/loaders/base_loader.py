"""Base loader module providing abstract base class for schema loaders."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from src.models import SchemaGraph


class BaseLoader(ABC):
    """Abstract base class for database schema loaders.

    Follows QueryWeaver's loader pattern:
    - extract_tables_info() → entities dict
    - extract_relationships() → relationships dict
    - extract_sample_values() → sample column values
    """

    def get_excluded_tables(self) -> set[str]:
        """Return table names that should be skipped during loading.

        Override in subclass to integrate with MetadataCatalog or other sources.
        """
        return set()

    @abstractmethod
    def extract_tables_info(self) -> dict[str, dict[str, Any]]:
        """Extract table and column information from the database.

        Returns:
            Dict keyed by table_name, each containing:
            - description: str
            - columns: dict[col_name, {type, nullable, key, description, sample_values}]
            - foreign_keys: list[{column, referenced_table, referenced_column}]
            - col_descriptions: list[str]  (for batch embedding)
        """

    @abstractmethod
    def extract_relationships(self) -> dict[str, list[dict[str, str]]]:
        """Extract all FK relationships from the database.

        Returns:
            Dict keyed by constraint_name, each containing a list of:
            - from: source table
            - to: target table
            - source_column: FK column
            - target_column: referenced column
        """

    @abstractmethod
    def get_row_count(self, table_name: str) -> int:
        """Get row count for a table. Returns 0 on error."""

    @abstractmethod
    def extract_sample_values(
        self, table_name: str, column_name: str, sample_size: int = 3
    ) -> list[str]:
        """Extract random sample values for a column.

        Returns list of string-converted sample values, or empty list.
        """

    def load(self, min_row_count: int = 1, always_include: set[str] | None = None) -> SchemaGraph:
        """Full extraction pipeline: introspect → filter → build SchemaGraph.

        Tables in always_include bypass the min_row_count filter (e.g. tables
        with explicit metadata that may be empty but still important to index).
        """
        from src.models import ColumnNode, ForeignKey, TableNode

        entities = self.extract_tables_info()
        excluded = self.get_excluded_tables()
        always_include = always_include or set()
        graph = SchemaGraph()

        # --- GET FQN PREFIX FROM SUBCLASS (TrinoLoader) IF AVAILABLE ---
        fqn_prefix = getattr(self, "fqn_prefix", "")

        for table_name, table_info in entities.items():
            if table_name in excluded:
                continue

            if table_name not in always_include:
                row_count = self.get_row_count(table_name)
                if row_count < min_row_count:
                    continue

            # --- CREATE FQN FOR MAIN TABLE ---
            fqn_table = f"{fqn_prefix}{table_name}"

            columns = []
            for col_name, col_info in table_info["columns"].items():
                columns.append(ColumnNode(
                    name=col_name,
                    data_type=col_info["type"],
                    description=col_info["description"],
                    table_name=fqn_table,  # <--- SET PARENT AS FQN
                    enum_values=col_info.get("sample_values", []),
                    nullable=col_info.get("nullable", True),
                ))

            foreign_keys = []
            for fk in table_info.get("foreign_keys", []):
                # --- CONVERT REFERENCE TABLE TO FQN ---
                ref_table = f"{fqn_prefix}{fk['referenced_table']}" if fqn_prefix else fk["referenced_table"]
                foreign_keys.append(ForeignKey(
                    column=fk["column"],
                    references_table=ref_table, # <--- SET TARGET AS FQN
                    references_column=fk["referenced_column"],
                ))

            graph.add_table(TableNode(
                name=fqn_table, # <--- STORE NODE NAME AS FQN
                description=table_info["description"],
                columns=columns,
                foreign_keys=foreign_keys,
            ))

        return graph
