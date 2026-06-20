"""FalkorDB graph loader — creates nodes, edges, and vector indices.

Follows the same pattern as QueryWeaver's graph_loader.py:
- Database → Table → Column hierarchy
- Foreign key REFERENCES edges
- Vector indices on Table.embedding and Column.embedding
"""

from __future__ import annotations

import logging

import numpy as np
from falkordb import FalkorDB, Graph

from src.embeddings import EmbeddingClient
from src.models import SchemaGraph, TableNode

logger = logging.getLogger(__name__)


def _vec_to_list(vec: list[float]) -> str:
    """Format embedding as FalkorDB vecf32 parameter."""
    return vec


class GraphLoader:
    """Loads schema into FalkorDB graph with vector indices."""

    def __init__(self, host: str, port: int, graph_name: str, embeddings: EmbeddingClient) -> None:
        self._db = FalkorDB(host=host, port=port)
        self._graph_name = graph_name
        self._embeddings = embeddings
        self._graph: Graph | None = None

    @property
    def graph(self) -> Graph:
        if self._graph is None:
            self._graph = self._db.select_graph(self._graph_name)
        return self._graph

    def drop_graph(self) -> None:
        """Drop existing graph to rebuild."""
        try:
            self._db.select_graph(self._graph_name).delete()
            logger.info("Dropped existing graph '%s'", self._graph_name)
        except Exception:
            pass
        self._graph = None

    def load(self, schema_graph: SchemaGraph) -> None:
        """Load schema into FalkorDB: create nodes, edges, and vector indices."""
        self.drop_graph()
        g = self.graph

        # Get embedding dimension
        sample = self._embeddings.embed_documents(["test"])
        vec_size = len(sample[0])
        logger.info("Embedding dimension: %d", vec_size)

        # Create vector indices
        try:
            g.query(
                f"CREATE VECTOR INDEX FOR (t:Table) ON (t.embedding) "
                f"OPTIONS {{dimension:{vec_size}, similarityFunction:'cosine'}}"
            )
            g.query(
                f"CREATE VECTOR INDEX FOR (c:Column) ON (c.embedding) "
                f"OPTIONS {{dimension:{vec_size}, similarityFunction:'cosine'}}"
            )
            g.query("CREATE INDEX FOR (t:Table) ON (t.name)")
            logger.info("Vector indices created")
        except Exception as e:
            logger.warning("Index creation warning: %s", e)

        # Embed and create Table nodes
        table_names = list(schema_graph.tables.keys())
        table_descriptions = [schema_graph.tables[t].description for t in table_names]
        logger.info("Embedding %d table descriptions...", len(table_descriptions))
        table_vectors = self._embeddings.embed_documents(table_descriptions)

        for name, desc, vec in zip(table_names, table_descriptions, table_vectors):
            table = schema_graph.tables[name]
            fk_str = "; ".join(f"{fk.column}->{fk.references_table}.{fk.references_column}" for fk in table.foreign_keys)
            g.query(
                "CREATE (:Table {name: $name, description: $desc, foreign_keys: $fks, embedding: vecf32($vec)})",
                params={"name": name, "desc": desc, "fks": fk_str, "vec": vec},
            )

        # Embed and create Column nodes (batched)
        for table_name, table_node in schema_graph.tables.items():
            col_descriptions = [col.description for col in table_node.columns]
            if not col_descriptions:
                continue

            col_vectors = self._embeddings.embed_documents(col_descriptions)

            for col, vec in zip(table_node.columns, col_vectors):
                enum_str = ", ".join(col.enum_values[:10]) if col.enum_values else ""
                g.query(
                    "CREATE (:Column {name: $name, type: $type, description: $desc, "
                    "table_name: $table, enum_values: $enums, embedding: vecf32($vec)})",
                    params={
                        "name": col.name,
                        "type": col.data_type,
                        "desc": col.description,
                        "table": table_name,
                        "enums": enum_str,
                        "vec": vec,
                    },
                )

            # Create BELONGS_TO edges
            for col in table_node.columns:
                g.query(
                    "MATCH (c:Column {name: $col_name, table_name: $table}), (t:Table {name: $table}) "
                    "CREATE (c)-[:BELONGS_TO]->(t)",
                    params={"col_name": col.name, "table": table_name},
                )

        # Create REFERENCES edges (foreign keys)
        for table_name, table_node in schema_graph.tables.items():
            for fk in table_node.foreign_keys:
                g.query(
                    "MATCH (c:Column {name: $src_col, table_name: $src_table}), "
                    "(r:Column {name: $ref_col, table_name: $ref_table}) "
                    "CREATE (c)-[:REFERENCES {rel_name: $rel}]->(r)",
                    params={
                        "src_col": fk.column,
                        "src_table": table_name,
                        "ref_col": fk.references_column,
                        "ref_table": fk.references_table,
                        "rel": f"{table_name}.{fk.column}->{fk.references_table}.{fk.references_column}",
                    },
                )

        logger.info("Graph loaded: %d tables, %d columns", len(table_names), sum(len(t.columns) for t in schema_graph.tables.values()))

    def find_tables_by_vector(self, query_embedding: list[float], top_k: int = 3) -> list[dict]:
        """KNN vector search on Table nodes."""
        result = self.graph.query(
            "CALL db.idx.vector.queryNodes('Table', 'embedding', $k, vecf32($vec)) "
            "YIELD node, score "
            "RETURN node.name AS name, node.description AS description, score",
            params={"k": top_k, "vec": query_embedding},
        )
        return [{"name": r[0], "description": r[1], "score": r[2]} for r in result.result_set]

    def find_columns_by_vector(self, query_embedding: list[float], top_k: int = 6) -> list[dict]:
        """KNN vector search on Column nodes → returns parent table names."""
        result = self.graph.query(
            "CALL db.idx.vector.queryNodes('Column', 'embedding', $k, vecf32($vec)) "
            "YIELD node, score "
            "RETURN node.table_name AS table_name, node.name AS col_name, score",
            params={"k": top_k, "vec": query_embedding},
        )
        return [{"table_name": r[0], "col_name": r[1], "score": r[2]} for r in result.result_set]

    def find_connected_tables(self, table_names: list[str]) -> list[str]:
        """Find FK-connected tables via undirected graph traversal (1-hop sphere)."""
        if not table_names:
            return []
        result = self.graph.query(
            "MATCH (c:Column)-[:BELONGS_TO]->(t:Table) "
            "WHERE t.name IN $names "
            "MATCH (c)-[:REFERENCES]-(r:Column)-[:BELONGS_TO]->(rt:Table) "
            "WHERE NOT rt.name IN $names "
            "RETURN DISTINCT rt.name AS name",
            params={"names": table_names},
        )
        return [r[0] for r in result.result_set]

    def find_connecting_tables(self, table_names: list[str]) -> list[str]:
        """Find bridge tables on shortest paths between all pairs (up to 6 hops)."""
        if len(table_names) < 2:
            return []
        from itertools import combinations
        pairs = [list(pair) for pair in combinations(table_names, 2)]
        try:
            result = self.graph.query(
                "UNWIND $pairs AS pair "
                "MATCH (a:Table {name: pair[0]}) "
                "MATCH (b:Table {name: pair[1]}) "
                "WITH a, b "
                "MATCH p = allShortestPaths((a)-[*..6]-(b)) "
                "UNWIND nodes(p) AS path_node "
                "WITH DISTINCT path_node "
                "WHERE 'Table' IN labels(path_node) "
                "RETURN path_node.name AS name",
                params={"pairs": pairs},
            )
            return [r[0] for r in result.result_set if r[0] not in table_names]
        except Exception as e:
            logger.debug("find_connecting_tables error: %s", e)
            return []

    def get_table_with_columns(self, table_name: str) -> dict | None:
        """Get a table and all its columns from the graph."""
        result = self.graph.query(
            "MATCH (t:Table {name: $name}) "
            "OPTIONAL MATCH (c:Column {table_name: $name}) "
            "RETURN t.name, t.description, t.foreign_keys, "
            "collect({name: c.name, type: c.type, enum_values: c.enum_values})",
            params={"name": table_name},
        )
        if not result.result_set:
            return None
        row = result.result_set[0]
        return {
            "name": row[0],
            "description": row[1],
            "foreign_keys": row[2],
            "columns": row[3],
        }

    def get_all_table_names(self) -> list[str]:
        """Get all table names from the graph."""
        result = self.graph.query("MATCH (t:Table) RETURN t.name")
        return [r[0] for r in result.result_set]
