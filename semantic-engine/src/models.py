"""Core data models for the semantic schema layer."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ForeignKey:
    """A foreign key relationship from a column to another table's column."""

    column: str
    references_table: str
    references_column: str


@dataclass
class ColumnNode:
    """A column in the schema graph, enriched with description and sample values."""

    name: str
    data_type: str
    description: str
    table_name: str
    enum_values: list[str] = field(default_factory=list)
    nullable: bool = True


@dataclass
class TableNode:
    """A table in the schema graph with its columns and relationships."""

    name: str
    description: str
    columns: list[ColumnNode] = field(default_factory=list)
    foreign_keys: list[ForeignKey] = field(default_factory=list)


@dataclass
class SchemaGraph:
    """In-memory graph of the database schema with FK adjacency."""

    tables: dict[str, TableNode] = field(default_factory=dict)
    adjacency: dict[str, set[str]] = field(default_factory=dict)

    def add_table(self, table: TableNode) -> None:
        self.tables[table.name] = table
        if table.name not in self.adjacency:
            self.adjacency[table.name] = set()
        for fk in table.foreign_keys:
            self.adjacency[table.name].add(fk.references_table)
            if fk.references_table not in self.adjacency:
                self.adjacency[fk.references_table] = set()
            self.adjacency[fk.references_table].add(table.name)

    def get_neighbors(self, table_name: str, max_hops: int = 1) -> set[str]:
        """Get FK-connected tables within max_hops."""
        visited: set[str] = set()
        frontier = {table_name}
        for _ in range(max_hops):
            next_frontier: set[str] = set()
            for t in frontier:
                if t in visited:
                    continue
                visited.add(t)
                next_frontier.update(self.adjacency.get(t, set()))
            frontier = next_frontier - visited
        visited.discard(table_name)
        return visited
