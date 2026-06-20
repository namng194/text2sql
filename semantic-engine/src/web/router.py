"""FastAPI router for the semantic engine API."""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException

from src.finder import SchemaFinder
from src.loaders.base_loader import BaseLoader
from src.schema_introspector import SchemaIntrospector
from src.web.schemas import (
    ColumnInfo,
    FindRequest,
    FindResponse,
    HealthResponse,
    RefreshResponse,
    TableInfo,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1")

# Module-level references set during app startup
_finder: SchemaFinder | None = None
_introspector: SchemaIntrospector | None = None
_loader: BaseLoader | None = None
_min_row_count: int = 1


def set_dependencies(
    finder: SchemaFinder,
    introspector: SchemaIntrospector,
    loader: BaseLoader | None = None,
    min_row_count: int = 1,
) -> None:
    """Set module-level dependencies (called during app lifespan)."""
    global _finder, _introspector, _loader, _min_row_count
    _finder = finder
    _introspector = introspector
    _loader = loader
    _min_row_count = min_row_count


@router.get("/health", response_model=HealthResponse)
async def health():
    if _finder is None:
        return HealthResponse(status="initializing", indexed=False, tables_indexed=0, columns_indexed=0)
    return HealthResponse(
        status="ok",
        indexed=_finder.is_indexed,
        tables_indexed=_finder.table_count,
        columns_indexed=_finder.column_count,
    )


@router.post("/find", response_model=FindResponse)
async def find_relevant_schema(request: FindRequest):
    if _finder is None or not _finder.is_indexed:
        raise HTTPException(status_code=503, detail="Schema not yet indexed")

    tables = _finder.find_relevant_tables(request.question, top_k=request.top_k)
    formatted = _finder.format_schema(tables)

    table_infos: list[TableInfo] = []
    for i, table in enumerate(tables):
        score = 1.0 - (i * 0.1)  # approximate ranking score
        table_infos.append(
            TableInfo(
                name=table.name,
                description=table.description,
                relevance_score=round(score, 3),
                columns=[
                    ColumnInfo(name=c.name, data_type=c.data_type, enum_values=c.enum_values) for c in table.columns
                ],
                foreign_keys=[f"{fk.column} → {fk.references_table}.{fk.references_column}" for fk in table.foreign_keys],
            )
        )

    return FindResponse(
        tables=table_infos,
        formatted_schema=formatted,
        total_tables_indexed=_finder.table_count,
    )


@router.post("/refresh", response_model=RefreshResponse)
async def refresh_schema():
    if _finder is None:
        raise HTTPException(status_code=503, detail="Service not initialized")

    try:
        # Prefer new loader if available, fallback to legacy introspector
        if _loader is not None:
            graph = _loader.load(min_row_count=_min_row_count)
        elif _introspector is not None:
            graph = _introspector.introspect()
        else:
            raise HTTPException(status_code=503, detail="No loader configured")

        _finder.index(graph)
        return RefreshResponse(
            success=True,
            tables_indexed=_finder.table_count,
            columns_indexed=_finder.column_count,
            message="Schema re-indexed successfully",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Schema refresh failed: %s", e)
        raise HTTPException(status_code=500, detail=f"Refresh failed: {e}")


@router.get("/schema")
async def get_full_schema():
    """Debug endpoint: return the full indexed schema."""
    if _finder is None or not _finder.is_indexed:
        raise HTTPException(status_code=503, detail="Schema not yet indexed")

    tables = _finder.find_relevant_tables("", top_k=100)
    return {"tables": [{"name": t.name, "description": t.description, "column_count": len(t.columns)} for t in tables]}
