"""Schema finder — orchestrates indexing and inference phases using FalkorDB.

Indexing: parses schema, generates embeddings, loads into FalkorDB graph with vector indices.
Inference: embeds user query, KNN search on graph, expands via FK traversal, formats results.
"""

from __future__ import annotations

import logging

from src.embeddings import EmbeddingClient
from src.graph_loader import GraphLoader
from src.models import SchemaGraph, TableNode

logger = logging.getLogger(__name__)


class SchemaFinder:
    """Orchestrates semantic schema search backed by FalkorDB."""

    def __init__(self, graph_loader: GraphLoader, embedding_client: EmbeddingClient) -> None:
        self._graph_loader = graph_loader
        self._embeddings = embedding_client
        self._schema: SchemaGraph | None = None
        self._indexed = False

    @property
    def is_indexed(self) -> bool:
        return self._indexed

    @property
    def table_count(self) -> int:
        if not self._indexed:
            return 0
        return len(self._graph_loader.get_all_table_names())

    @property
    def column_count(self) -> int:
        if not self._indexed or self._schema is None:
            return 0
        return sum(len(t.columns) for t in self._schema.tables.values())

    def index(self, graph: SchemaGraph) -> None:
        """Load schema into FalkorDB graph with vector indices (indexing phase)."""
        self._schema = graph
        logger.info("Loading schema into FalkorDB graph...")
        self._graph_loader.load(graph)
        self._indexed = True
        logger.info(
            "Indexing complete: %d tables, %d columns loaded into FalkorDB",
            len(graph.tables),
            sum(len(t.columns) for t in graph.tables.values()),
        )

    def find_relevant_tables(self, question: str, top_k: int = 3) -> list[TableNode]:
        """Find tables relevant to a natural language question (inference phase).

        Uses QueryWeaver's multi-strategy approach:
        1. KNN on Table embeddings
        2. KNN on Column embeddings → parent tables
        3. 1-hop FK sphere expansion (undirected)
        4. allShortestPaths bridge table discovery
        """
        if not self._indexed or self._schema is None:
            logger.warning("Schema not indexed — returning empty result")
            return []

        query_vector = self._embeddings.embed_query(question)
        found_tables: dict[str, float] = {}

        # Strategy 1: KNN search on Table node embeddings
        table_results = self._graph_loader.find_tables_by_vector(query_vector, top_k=top_k)
        for result in table_results:
            found_tables[result["name"]] = max(found_tables.get(result["name"], 0), result["score"])

        # Strategy 2: KNN search on Column node embeddings → parent tables
        column_results = self._graph_loader.find_columns_by_vector(query_vector, top_k=top_k * 2)
        for result in column_results:
            table_name = result["table_name"]
            found_tables[table_name] = max(found_tables.get(table_name, 0), result["score"] * 0.9)

        # Strategy 3: Expand via undirected FK traversal (1-hop sphere)
        initial_tables = list(found_tables.keys())
        connected = self._graph_loader.find_connected_tables(initial_tables)
        for neighbor in connected:
            if neighbor not in found_tables:
                found_tables[neighbor] = 0.5

        # Strategy 4: Find bridge tables on shortest paths between discovered tables
        bridge_tables = self._graph_loader.find_connecting_tables(initial_tables)
        for bridge in bridge_tables:
            if bridge not in found_tables:
                found_tables[bridge] = 0.4

        # Sort by relevance and return TableNodes
        sorted_tables = sorted(found_tables.items(), key=lambda x: x[1], reverse=True)
        results: list[TableNode] = []
        for table_name, _ in sorted_tables:
            if table_name in self._schema.tables:
                results.append(self._schema.tables[table_name])

        return results

    def format_schema(self, tables: list[TableNode]) -> str:
        """Format tables as a detailed data dictionary for agent consumption.

        Output format per table:
        - Table description
        - Column list with: name | type | description | notes
        - FK relationships
        - Type-specific usage hints
        """
        parts: list[str] = []

        # Collect type hints
        has_varbinary = False
        has_datetime = False

        for table in tables:
            lines: list[str] = []

            # Table header
            if table.description and not table.description.startswith("Table "):
                lines.append(f"## Table '{table.name}': {table.description}")
            else:
                lines.append(f"## Table '{table.name}'")

            # Column data dictionary
            lines.append("Columns:")
            for col in table.columns:
                dtype = col.data_type
                dtype_upper = dtype.upper()

                # Track types for hints
                if "VARBINARY" in dtype_upper:
                    has_varbinary = True
                if "TIMESTAMP" in dtype_upper or "DATE" in dtype_upper or "DATETIME" in dtype_upper:
                    has_datetime = True

                # Build column entry: "  - name (TYPE): description"
                entry = f"  - {col.name} ({dtype})"

                # Add rich description if available
                if col.description and col.description != col.name and col.description != f"{col.name} ({dtype})":
                    # Strip the "name (TYPE)" prefix if description already contains it
                    desc = col.description
                    bare_prefix = f"{col.name} ({dtype})"
                    if desc.startswith(bare_prefix):
                        desc = desc[len(bare_prefix):].strip().lstrip("—").strip()
                    if desc:
                        entry += f": {desc}"

                if col.enum_values:
                    entry += f" [sample values: {', '.join(col.enum_values[:5])}]"

                lines.append(entry)

            # FK relationships
            if table.foreign_keys:
                lines.append("Relationships:")
                for fk in table.foreign_keys:
                    lines.append(f"  - {fk.column} → {fk.references_table}.{fk.references_column}")

            parts.append("\n".join(lines))

        # Add type-specific usage hints at the top
        hints: list[str] = []
        if has_varbinary:
            hints.append(
                "IMPORTANT — VARBINARY columns contain UTF-8 encoded strings. "
                "Use FROM_UTF8(column) to read them. "
                "Do NOT use CAST(column AS VARCHAR) — it will fail with TYPE_MISMATCH. "
                "Do NOT wrap non-VARBINARY columns (TIMESTAMP, INTEGER, etc.) with FROM_UTF8()."
            )
        if has_datetime:
            hints.append(
                "TIMESTAMP/DATETIME columns: use directly without FROM_UTF8(). "
                "Filter with: WHERE time_col >= TIMESTAMP '2025-01-01 00:00:00'. "
                "Truncate with: date_trunc('hour', time_col)."
            )

        header = "\n".join(hints) + "\n\n" if hints else ""
        return header + "\n\n".join(parts)
