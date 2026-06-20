"""Pydantic request/response schemas for the SOC NLQ API.

Separated from the router to keep concerns clean and enable reuse in tests.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class ExecutionMode(str, Enum):
    """How the agent handles SQL execution."""

    HUMAN_APPROVAL = "human_approval"
    AUTO = "auto"


class AgentStatus(str, Enum):
    """Status of an agent response."""

    COMPLETED = "completed"
    WAITING_APPROVAL = "waiting_approval"


# ---------------------------------------------------------------------------
# Shared sub-models
# ---------------------------------------------------------------------------


class ConversationTurn(BaseModel):
    """A single turn in conversation history."""

    role: str = Field(pattern="^(user|assistant)$")
    content: str


class AgentStep(BaseModel):
    """A single step in the agent's reasoning chain."""

    tool_name: str = Field(description="Name of the tool invoked.")
    tool_input: str = Field(description="Input passed to the tool.")
    tool_output: str = Field(default="", description="Raw output returned by the tool.")


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------


class ChatRequest(BaseModel):
    """Submit a natural-language query to the SOC agent."""

    message: str = Field(
        ...,
        min_length=1,
        max_length=4000,
        description="The analyst's natural-language question.",
    )
    execution_mode: ExecutionMode = Field(
        default=ExecutionMode.HUMAN_APPROVAL,
        description=(
            "`human_approval` pauses before SQL execution. "
            "`auto` executes immediately."
        ),
    )
    conversation_history: list[ConversationTurn] = Field(
        default_factory=list,
        description="Prior conversation turns (last 8 used).",
    )


class ApproveRequest(BaseModel):
    """Approve or reject a pending SQL query."""

    thread_id: str = Field(
        ...,
        min_length=1,
        description="Thread ID from the original `/chat` response.",
    )
    approved: bool = Field(
        ...,
        description="`true` to execute, `false` to reject and replan.",
    )
    reason: str | None = Field(
        default=None,
        max_length=2000,
        description="Rejection reason (shown to agent for replanning).",
    )


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class ChatResponse(BaseModel):
    """Unified response for both `/chat` and `/chat/approve`.

    - ``status=waiting_approval``: graph paused — `thread_id` + `generated_sql` populated.
    - ``status=completed``: final answer — `output`, `rows` populated.
    """

    status: AgentStatus
    thread_id: str
    intent: str
    output: str = Field(default="", description="Agent's natural-language response.")
    steps: list[AgentStep] = Field(default_factory=list)
    generated_sql: str | None = Field(default=None)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    row_count: int = Field(default=0)


class HealthResponse(BaseModel):
    status: str = "ok"
