"""Application-level exceptions and FastAPI error handlers."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class ServiceNotReady(Exception):
    """Raised when the service container is not yet initialized."""


class AgentError(Exception):
    """Raised when the agent graph encounters an unrecoverable error."""

    def __init__(self, detail: str, thread_id: str | None = None):
        self.detail = detail
        self.thread_id = thread_id
        super().__init__(detail)


class ThreadNotFound(Exception):
    """Raised when a thread_id doesn't exist in the checkpointer."""

    def __init__(self, thread_id: str):
        self.thread_id = thread_id
        super().__init__(f"Thread '{thread_id}' not found or expired")


def register_exception_handlers(app: FastAPI) -> None:
    """Attach custom exception handlers to the FastAPI app."""

    @app.exception_handler(ServiceNotReady)
    async def _service_not_ready(_: Request, exc: ServiceNotReady) -> JSONResponse:
        return JSONResponse(status_code=503, content={"error": "service_not_ready", "detail": str(exc)})

    @app.exception_handler(AgentError)
    async def _agent_error(_: Request, exc: AgentError) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content={"error": "agent_error", "detail": exc.detail, "thread_id": exc.thread_id},
        )

    @app.exception_handler(ThreadNotFound)
    async def _thread_not_found(_: Request, exc: ThreadNotFound) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"error": "thread_not_found", "detail": str(exc), "thread_id": exc.thread_id},
        )
