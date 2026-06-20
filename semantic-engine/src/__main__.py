"""FastAPI application entrypoint for the semantic engine service."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from src.config import load_config
from src.embeddings import EmbeddingClient
from src.finder import SchemaFinder
from src.graph_loader import GraphLoader
from src.loaders.metadata_catalog import MetadataCatalog
from src.loaders.trino_loader import TrinoLoader
from src.schema_introspector import SchemaIntrospector
from src.web.router import router, set_dependencies

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup: introspect schema and load into FalkorDB graph."""
    config = load_config()

    logging.basicConfig(level=getattr(logging, config.log_level), format="%(levelname)s | %(name)s | %(message)s")

    logger.info("Starting semantic engine service on port %d", config.port)

    # Load developer-provided metadata catalog (YAML files)
    catalog = MetadataCatalog(config.metadata_dir)
    catalog.load()

    # Initialize components — use TrinoLoader (QueryWeaver pattern) for schema extraction
    loader = TrinoLoader(config.trino_uri, catalog=catalog)
    # Keep legacy introspector for backward-compat API (refresh endpoint)
    introspector = SchemaIntrospector(config.trino_uri, min_row_count=config.min_row_count)
    embedding_client = EmbeddingClient(
        api_base=config.openai_api_base,
        api_key=config.openai_api_key,
        model=config.embedding_model,
        max_tokens=config.embedding_max_tokens,
    )
    graph_loader = GraphLoader(
        host=config.falkordb_host,
        port=config.falkordb_port,
        graph_name=config.graph_name,
        embeddings=embedding_client,
    )
    finder = SchemaFinder(graph_loader, embedding_client)

    set_dependencies(finder, introspector, loader=loader, min_row_count=config.min_row_count)

    # Auto-index schema once at startup (retry up to 3 times for embedding model readiness)
    for attempt in range(1, 4):
        try:
            logger.info("Auto-indexing schema from Trino (attempt %d/3)...", attempt)
            graph = loader.load(
                min_row_count=config.min_row_count,
                always_include=set(catalog.included_tables),
            )
            finder.index(graph)
            logger.info("Schema indexed: %d tables, %d columns", finder.table_count, finder.column_count)
            break
        except Exception as e:
            logger.warning("Auto-index attempt %d failed: %s", attempt, e)
            if attempt < 3:
                await asyncio.sleep(10)

    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="SOC Semantic Engine",
        description="FalkorDB graph-powered semantic schema search for intelligent context retrieval",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.include_router(router)
    return app


if __name__ == "__main__":
    config = load_config()
    uvicorn.run(
        "src.__main__:create_app",
        factory=True,
        host="0.0.0.0",
        port=config.port,
        log_level=config.log_level.lower(),
    )
