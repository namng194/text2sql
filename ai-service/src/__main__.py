"""FastAPI application entrypoint.

Run with::

    python -m src            # uses uvicorn
    uvicorn src.__main__:app # direct uvicorn
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.config import load_config
from src.globals import create_service_container
from src.web.platform.router import router as platform_router, set_platform_dependencies
from src.web.platform.thread_store import ThreadStore
from src.web.v1.dependencies import set_graph
from src.web.v1.exceptions import register_exception_handlers
from src.web.v1.routers.chat import router as chat_router

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

_container = None


@asynccontextmanager
async def lifespan(application: FastAPI):
    global _container
    config = load_config()

    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    )

    _container = create_service_container(config)
    compiled_graph = _container.agent.compiled_graph
    set_graph(compiled_graph)

    thread_store = ThreadStore()
    set_platform_dependencies(compiled_graph, thread_store)

    logger.info("SOC Agentic Platform started (port %d)", config.api_port)
    yield
    logger.info("SOC Agentic Platform shutting down")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

API_DESCRIPTION = """\
REST API for the **SOC Agentic Platform** — a LangGraph-powered natural language
interface for querying and analyzing Security Operations Center log data.
"""

app = FastAPI(
    title="SOC Agentic Platform",
    summary="LangGraph-powered natural language security log analysis",
    description=API_DESCRIPTION,
    version="0.5.0",
    contact={"name": "Applied AI — Phoenix Team"},
    license_info={"name": "Proprietary"},
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

app.include_router(chat_router)
app.include_router(platform_router)
register_exception_handlers(app)


if __name__ == "__main__":
    import uvicorn

    _cfg = load_config()
    uvicorn.run(
        "src.__main__:app",
        host="0.0.0.0",
        port=_cfg.api_port,
        reload=False,
    )
