"""Core memory service wrapping Graphiti + FalkorDB.

Provides three types of memory:
- Query memory: SQL queries with success/fail status (vector similarity search)
- Episodic memory: Summarized conversation turns (Graphiti auto-extraction)
- Entity memory: User preferences and database facts (graph nodes)
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any

from src.providers.memory.config import MemoryConfig

logger = logging.getLogger(__name__)


class MemoryService:
    """Long-term memory backed by Graphiti + FalkorDB."""

    def __init__(self, enabled: bool, client: Any = None, driver: Any = None, config: MemoryConfig | None = None):
        self.enabled = enabled
        self._client = client
        self._driver = driver
        self._config = config

    @classmethod
    async def create(cls, config: MemoryConfig) -> "MemoryService":
        """Factory method. Returns disabled instance if MEMORY_ENABLED=false."""
        if not config.enabled:
            logger.info("Memory disabled (MEMORY_ENABLED=false)")
            return cls(enabled=False)

        try:
            from falkordb.asyncio import FalkorDB
            from graphiti_core import Graphiti
            from graphiti_core.driver.falkordb_driver import FalkorDriver
            from graphiti_core.embedder import OpenAIEmbedder, OpenAIEmbedderConfig

            db = FalkorDB(host=config.falkordb_host, port=config.falkordb_port)
            falkor_driver = FalkorDriver(falkor_db=db, database=config.graph_name)

            embedder = OpenAIEmbedder(
                config=OpenAIEmbedderConfig(
                    api_key=config.openai_api_key,
                    api_url=config.openai_api_base,
                    embedding_model=config.embedding_model,
                    embedding_dim=config.embedding_dim,
                )
            )

            graphiti_client = Graphiti(
                graph_driver=falkor_driver,
                embedder=embedder,
            )

            instance = cls(enabled=True, client=graphiti_client, driver=falkor_driver, config=config)
            await instance._ensure_schema()
            logger.info("MemoryService initialized (graph=%s)", config.graph_name)
            return instance

        except Exception as e:
            logger.warning("Failed to initialize MemoryService, disabling: %s", e)
            return cls(enabled=False)

    async def _ensure_schema(self) -> None:
        """Create entity nodes and vector index if they don't exist."""
        try:
            dim = self._config.embedding_dim if self._config else 768
            await self._driver.execute_query(
                f"CREATE VECTOR INDEX IF NOT EXISTS FOR (p:Query) ON (p.embeddings) "
                f"OPTIONS {{dimension:{dim}, similarityFunction:'euclidean'}}"
            )

            check = "MATCH (n:Entity {name: 'soc_database'}) RETURN n.uuid AS uuid LIMIT 1"
            result = await self._driver.execute_query(check)
            if not result[0]:
                node_uuid = str(uuid.uuid4())
                create_q = """
                    MERGE (n:Entity {uuid: $uuid})
                    SET n.name = 'soc_database'
                    SET n.summary = 'SOC security log database accessed via Trino'
                    SET n.created_at = $created_at
                    RETURN n.uuid AS uuid
                """
                await self._driver.execute_query(
                    create_q, uuid=node_uuid, created_at=datetime.now().isoformat()
                )
                logger.info("Created soc_database entity node")
        except Exception as e:
            logger.warning("Schema setup warning: %s", e)

    async def retrieve(self, query: str) -> str:
        """Search memory for relevant context. Returns formatted string for injection."""
        if not self.enabled:
            return ""
        try:
            similar_queries_task = self._retrieve_similar_queries(query, limit=5)
            database_facts_task = self._search_database_facts(query, limit=5)
            similar_queries, database_facts = await asyncio.gather(
                similar_queries_task, database_facts_task, return_exceptions=True
            )
            if isinstance(similar_queries, Exception):
                logger.warning("Similar queries search failed: %s", similar_queries)
                similar_queries = []
            if isinstance(database_facts, Exception):
                logger.warning("Database facts search failed: %s", database_facts)
                database_facts = ""

            return self._format_context(similar_queries, database_facts)
        except Exception as e:
            logger.warning("Memory retrieval error: %s", e)
            return ""

    async def save(
        self,
        question: str,
        sql: str | None,
        success: bool,
        error: str = "",
        summary: str = "",
    ) -> None:
        """Save query memory and episode. Fire-and-forget; errors are logged."""
        if not self.enabled or not sql:
            return
        try:
            tasks = [self._save_query_memory(question, sql, success, error)]
            if summary:
                tasks.append(self._add_episode(question, sql, success, summary))
            await asyncio.gather(*tasks, return_exceptions=True)
        except Exception as e:
            logger.warning("Memory save error: %s", e)

    # ------------------------------------------------------------------
    # Internal methods
    # ------------------------------------------------------------------

    async def _retrieve_similar_queries(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        """Vector search for similar past queries."""
        try:
            from graphiti_core.embedder import OpenAIEmbedder

            embedder: OpenAIEmbedder = self._client.embedder
            embedding = await embedder.create(input=[query])
            query_embedding = embedding[0]

            cypher = """
                CALL db.idx.vector.queryNodes('Query', 'embeddings', $limit, vecf32($embedding))
                    YIELD node, score
                    MATCH (db:Entity {name: 'soc_database'})-[r]->(node)
                    RETURN node {
                        .user_query,
                        .sql_query,
                        .success,
                        .error
                    } AS query_data,
                    score
                    ORDER BY score ASC
                    LIMIT $limit
            """
            records, _, _ = await self._driver.execute_query(
                cypher, embedding=query_embedding, limit=limit
            )
            return [r["query_data"] for r in records] if records else []
        except Exception as e:
            logger.debug("Similar queries search error: %s", e)
            return []

    async def _search_database_facts(self, query: str, limit: int = 5) -> str:
        """Search Graphiti for database facts using the soc_database entity as center."""
        try:
            center_q = "MATCH (e:Entity {name: 'soc_database'}) RETURN e.uuid AS uuid"
            result, _, _ = await self._driver.execute_query(center_q)
            if not result:
                return ""
            center_uuid = result[0]["uuid"]

            results = await self._client.search(
                query=query,
                center_node_uuid=center_uuid,
                num_results=limit,
            )
            if not results:
                return ""
            facts = [r.fact for r in results if hasattr(r, "fact")]
            return "\n".join(facts) if facts else ""
        except Exception as e:
            logger.debug("Database facts search error: %s", e)
            return ""

    async def _save_query_memory(self, question: str, sql: str, success: bool, error: str) -> None:
        """Save a query as a node linked to the database entity."""
        try:
            from graphiti_core.embedder import OpenAIEmbedder

            embedder: OpenAIEmbedder = self._client.embedder
            embedding = await embedder.create(input=[question])
            query_embedding = embedding[0]

            relationship_type = "SUCCESS" if success else "FAILED"
            cypher = f"""
                MATCH (db:Entity {{name: 'soc_database'}})
                CREATE (q:Query {{
                    uuid: $uuid,
                    user_query: $user_query,
                    sql_query: $sql_query,
                    success: $success,
                    error: $error,
                    timestamp: timestamp(),
                    embeddings: vecf32($embedding)
                }})
                CREATE (db)-[:{relationship_type} {{timestamp: timestamp()}}]->(q)
                RETURN q.uuid AS uuid
            """
            await self._driver.execute_query(
                cypher,
                uuid=str(uuid.uuid4()),
                user_query=question,
                sql_query=sql,
                success=success,
                error=error or "",
                embedding=query_embedding,
            )
        except Exception as e:
            logger.warning("Save query memory error: %s", e)

    async def _add_episode(self, question: str, sql: str, success: bool, summary: str) -> None:
        """Add an episodic memory via Graphiti's episode API."""
        try:
            from graphiti_core.nodes import EpisodeType

            status = "succeeded" if success else "failed"
            episode_body = (
                f"User asked: {question}\n"
                f"SQL generated: {sql}\n"
                f"Result: {status}\n"
                f"Analysis: {summary[:1000]}"
            )
            await self._client.add_episode(
                name=f"soc_query_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
                episode_body=episode_body,
                source=EpisodeType.message,
                reference_time=datetime.now(),
                source_description="SOC analyst query interaction",
            )
        except Exception as e:
            logger.warning("Add episode error: %s", e)

    def _format_context(self, similar_queries: list[dict[str, Any]], database_facts: str) -> str:
        """Format retrieved memory into a context string for the system prompt."""
        parts: list[str] = []

        if database_facts:
            parts.append(f"DATABASE FACTS (from prior sessions):\n{database_facts}")

        if similar_queries:
            successful = [q for q in similar_queries if q.get("success")]
            failed = [q for q in similar_queries if not q.get("success")]

            if successful:
                lines = ["SUCCESSFUL QUERY PATTERNS (learn from these):"]
                for i, q in enumerate(successful[:3], 1):
                    lines.append(f"  {i}. \"{q.get('user_query', '')}\" → {q.get('sql_query', '')}")
                parts.append("\n".join(lines))

            if failed:
                lines = ["FAILED QUERY PATTERNS (avoid these):"]
                for i, q in enumerate(failed[:3], 1):
                    lines.append(f"  {i}. \"{q.get('user_query', '')}\" → {q.get('sql_query', '')} | Error: {q.get('error', '')}")
                parts.append("\n".join(lines))

        return "\n\n".join(parts)
