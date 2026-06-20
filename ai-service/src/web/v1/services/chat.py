"""Chat service — orchestrates the LangGraph agent for SOC NLQ.

Implements human-in-the-loop approval via LangGraph interrupt/resume.
A single compiled graph with checkpointer serves both ``auto`` and
``human_approval`` modes.

Responsibilities:
- Build LangChain messages from raw conversation history.
- Invoke/resume the graph with proper config.
- Translate graph state snapshots into typed response objects.
"""

from __future__ import annotations

import ast
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from src.config import GRAPH_RECURSION_LIMIT
from src.core.entities import Intent
from src.web.tracing import _thread_trace_map, make_langfuse_handler as _make_langfuse_handler
from src.web.v1.exceptions import AgentError, ThreadNotFound
from src.web.v1.schemas import AgentStatus

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Service response DTO
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChatResult:
    """Typed result returned by the chat service layer."""

    status: AgentStatus
    thread_id: str
    intent: str = "out_of_scope"
    output: str = ""
    steps: list[dict[str, str]] = field(default_factory=list)
    generated_sql: str | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)

    @property
    def row_count(self) -> int:
        return len(self.rows)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def run_chat(
    *,
    message: str,
    execution_mode: str,
    conversation_history: list[dict[str, str]],
    graph: Any,
) -> ChatResult:
    """Start a new agent session.

    Returns immediately if the agent finishes (auto mode, greeting, etc.).
    Returns with ``status=waiting_approval`` if the graph interrupts.
    """
    thread_id = str(uuid.uuid4())
    messages = _build_messages(conversation_history, message)
    config = _make_config(thread_id)

    handler = _make_langfuse_handler()
    if handler is not None:
        config["callbacks"] = [handler]

    try:
        await graph.ainvoke(
            {
                "messages": messages,
                "intent": "",
                "execution_mode": execution_mode,
                "generated_sql": None,
                "steps": [],
            },
            config=config,
        )
    except GraphRecursionError:
        logger.warning("Recursion limit reached (thread=%s)", thread_id)
        return ChatResult(
            status=AgentStatus.COMPLETED,
            thread_id=thread_id,
            intent=Intent.SOC_QUERY.value,
            output=(
                "The agent exceeded its reasoning limit. "
                "Please try rephrasing or simplifying your question."
            ),
        )
    except Exception as exc:
        raise AgentError(str(exc), thread_id=thread_id) from exc
    finally:
        # Capture the trace_id produced by this invocation so that the
        # human-approval resume step can continue the same Langfuse trace.
        if handler is not None and getattr(handler, "last_trace_id", None):
            _thread_trace_map[thread_id] = handler.last_trace_id

    result = await _snapshot_to_result(graph, config, thread_id)
    # If the graph completed without pausing (auto mode / greeting), there is no
    # approve step — remove the trace mapping immediately to avoid a memory leak.
    if result.status != AgentStatus.WAITING_APPROVAL:
        _thread_trace_map.pop(thread_id, None)
    return result


async def run_approve(
    *,
    thread_id: str,
    approved: bool,
    graph: Any,
    reason: str | None = None,
) -> ChatResult:
    """Resume a paused graph after analyst decision."""
    config = _make_config(thread_id)

    # Re-use the trace that was opened by run_chat so the approval step is
    # nested inside the same Langfuse trace (full flow in one view).
    stored_trace_id = _thread_trace_map.get(thread_id)
    handler = _make_langfuse_handler(trace_id=stored_trace_id)
    if handler is not None:
        config["callbacks"] = [handler]

    # Verify thread exists
    snapshot = await graph.aget_state(config)
    if not snapshot.values:
        raise ThreadNotFound(thread_id)

    decision: dict[str, Any] = {"approved": approved}
    if reason:
        decision["reason"] = reason

    try:
        await graph.ainvoke(Command(resume=decision), config=config)
    except GraphRecursionError:
        logger.warning("Recursion limit during resume (thread=%s)", thread_id)
        return ChatResult(
            status=AgentStatus.COMPLETED,
            thread_id=thread_id,
            intent=Intent.SOC_QUERY.value,
            output="The agent exceeded its reasoning limit during execution.",
        )
    except Exception as exc:
        raise AgentError(str(exc), thread_id=thread_id) from exc
    finally:
        # Clean up the trace mapping once the full flow is done (or on error).
        _thread_trace_map.pop(thread_id, None)

    return await _snapshot_to_result(graph, config, thread_id)


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _make_config(thread_id: str) -> dict:
    return {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": GRAPH_RECURSION_LIMIT,
    }


async def _snapshot_to_result(graph: Any, config: dict, thread_id: str) -> ChatResult:
    """Convert a LangGraph state snapshot into a typed ChatResult."""
    snapshot = await graph.aget_state(config)
    values = snapshot.values
    intent = values.get("intent", "out_of_scope")

    # Detect interrupt (human approval pending)
    if snapshot.next:
        interrupt_value = _extract_interrupt(snapshot)
        if interrupt_value is not None:
            return ChatResult(
                status=AgentStatus.WAITING_APPROVAL,
                thread_id=thread_id,
                intent=intent,
                output=_last_ai_text(values),
                steps=_steps_from_messages(values),
                generated_sql=interrupt_value.get("sql"),
            )

    # Graph completed normally
    steps = values.get("steps", [])
    rows = _extract_rows(steps)

    return ChatResult(
        status=AgentStatus.COMPLETED,
        thread_id=thread_id,
        intent=intent,
        output=_last_ai_final(values),
        steps=steps,
        generated_sql=values.get("generated_sql"),
        rows=rows,
    )


def _extract_interrupt(snapshot: Any) -> dict | None:
    """Pull the first interrupt value from a state snapshot, if present."""
    for task in snapshot.tasks:
        if hasattr(task, "interrupts") and task.interrupts:
            return task.interrupts[0].value
    return None


def _extract_rows(steps: list[dict]) -> list[dict]:
    """Parse query result rows from tool output."""
    for step in steps:
        if step.get("tool_name") == "execute_sql_query":
            parsed = _safe_parse_list(step.get("tool_output", ""))
            if parsed:
                return parsed
    return []


def _build_messages(
    history: list[dict[str, str]],
    current: str,
) -> list[HumanMessage | AIMessage]:
    msgs: list[HumanMessage | AIMessage] = []
    for turn in history[-8:]:
        role, content = turn.get("role", ""), turn.get("content", "")
        if role == "user":
            msgs.append(HumanMessage(content=content))
        elif role == "assistant":
            msgs.append(AIMessage(content=content))
    msgs.append(HumanMessage(content=current))
    return msgs


def _last_ai_final(values: dict) -> str:
    """Last AI message without tool_calls (the actual answer)."""
    for msg in reversed(values.get("messages", [])):
        if isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content.strip():
            if not msg.tool_calls:
                return msg.content
    return ""


def _last_ai_text(values: dict) -> str:
    """Last AI message content (may include tool_calls context)."""
    for msg in reversed(values.get("messages", [])):
        if isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content.strip():
            return msg.content
    return ""


def _steps_from_messages(values: dict) -> list[dict]:
    """Extract tool call steps from messages (before extract_result runs)."""
    steps: list[dict] = []
    for msg in values.get("messages", []):
        if isinstance(msg, AIMessage) and msg.tool_calls:
            for tc in msg.tool_calls:
                steps.append({
                    "tool_name": tc["name"],
                    "tool_input": _args_to_str(tc.get("args", {})),
                    "tool_output": "",
                })
    return steps


def _args_to_str(args: dict | str) -> str:
    if isinstance(args, str):
        return args
    return args.get("query", args.get("input", str(args)))


def _safe_parse_list(raw: str) -> list[dict] | None:
    """Safely parse a Python list literal from tool output."""
    if not raw or raw.strip() in ("", "[]"):
        return None
    try:
        data = ast.literal_eval(raw)
        if isinstance(data, list) and data:
            return data
    except (ValueError, SyntaxError):
        pass
    return None
