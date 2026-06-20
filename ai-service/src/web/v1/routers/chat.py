"""Chat router — thin HTTP layer delegating to the chat service.

No business logic here. Handles:
- Request validation (via Pydantic schemas)
- Dependency injection (via FastAPI Depends)
- Response serialization
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from src.web.v1.dependencies import get_graph
from src.web.v1.schemas import (
    AgentStep,
    ApproveRequest,
    ChatRequest,
    ChatResponse,
    HealthResponse,
)
from src.web.v1.services.chat import ChatResult, run_approve, run_chat

router = APIRouter(prefix="/api/v1", tags=["SOC NLQ"])

Graph = Annotated[Any, Depends(get_graph)]


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness/readiness probe."""
    return HealthResponse()


@router.post(
    "/chat",
    response_model=ChatResponse,
    summary="Send a message to the SOC agent",
    description=(
        "In `human_approval` mode, the graph pauses and returns "
        "`status=waiting_approval` with the proposed SQL. "
        "Forward the `thread_id` to `POST /chat/approve`."
    ),
)
async def chat(req: ChatRequest, graph: Graph) -> ChatResponse:
    result = await run_chat(
        message=req.message,
        execution_mode=req.execution_mode.value,
        conversation_history=[t.model_dump() for t in req.conversation_history],
        graph=graph,
    )
    return _to_response(result)


@router.post(
    "/chat/approve",
    response_model=ChatResponse,
    summary="Approve or reject a pending SQL query",
    description=(
        "Resumes a paused graph. Approve executes the SQL and returns analysis. "
        "Reject triggers replanning (may return `waiting_approval` again)."
    ),
)
async def approve(req: ApproveRequest, graph: Graph) -> ChatResponse:
    result = await run_approve(
        thread_id=req.thread_id,
        approved=req.approved,
        graph=graph,
        reason=req.reason,
    )
    return _to_response(result)


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------


def _to_response(result: ChatResult) -> ChatResponse:
    """Map service DTO to API response model."""
    return ChatResponse(
        status=result.status,
        thread_id=result.thread_id,
        intent=result.intent,
        output=result.output,
        steps=[AgentStep(**s) for s in result.steps],
        generated_sql=result.generated_sql,
        rows=result.rows,
        row_count=result.row_count,
    )
