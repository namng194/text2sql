"""Node functions for the SOC LangGraph."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.types import interrupt

from src.config import MAX_AGENT_STEPS
from src.core.entities import Intent
from src.pipelines.generation.state import SOCGraphState
from src.pipelines.generation.utils.summarizer import compress_history, compress_user_messages
from src.pipelines.prompts import (
    FORCE_FINALIZE_PROMPT,
    GREETING_RESPONSE,
    INTENT_CLASSIFICATION_PROMPT,
    OUT_OF_SCOPE_RESPONSE,
    get_system_prompt,
)

logger = logging.getLogger(__name__)


def _strip_thinking_blocks(content: str) -> str:
    """Remove chain-of-thought reasoning blocks emitted by some models (e.g. Qwen3).

    Strips ``<think>…</think>`` and ``<thinking>…</thinking>`` so they never
    accumulate in message history.  This prevents the token explosion that occurs
    when every AI turn carries thousands of reasoning tokens re-read in full on
    the next call.
    """
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL)
    content = re.sub(r"<thinking>.*?</thinking>", "", content, flags=re.DOTALL)
    return content.strip()


# ---------------------------------------------------------------------------
# Intent classification node
# ---------------------------------------------------------------------------


def create_classify_intent_node(llm: BaseChatModel):
    """Return a node function that classifies user intent via the LLM."""

    def classify_intent(state: SOCGraphState, config: RunnableConfig) -> dict[str, Any]:
        existing = state.get("intent", "")
        if existing:
            return {"intent": existing}

        last_human = _last_human_text(state)
        prompt = INTENT_CLASSIFICATION_PROMPT.format(user_input=last_human)
        response = llm.invoke([HumanMessage(content=prompt)], config)

        raw = response.content if isinstance(response.content, str) else str(response.content)
        # Strip reasoning blocks so JSON is not wrapped by <thinking> tags.
        raw = _strip_thinking_blocks(raw)

        try:
            parsed = json.loads(raw.strip())
            intent = parsed["intent"]
        except (json.JSONDecodeError, KeyError):
            logger.warning("Intent parse error, raw=%s", raw[:200])
            intent = "out_of_scope"

        return {"intent": intent}

    return classify_intent


# ---------------------------------------------------------------------------
# Non-query response node
# ---------------------------------------------------------------------------


def respond_non_query(state: SOCGraphState) -> dict[str, Any]:
    """Produce a canned response for greetings / out-of-scope intents."""
    intent = state.get("intent", "out_of_scope")
    if intent == Intent.GREETING.value:
        text = GREETING_RESPONSE
    else:
        text = OUT_OF_SCOPE_RESPONSE

    return {"messages": [AIMessage(content=text)]}


# ---------------------------------------------------------------------------
# Agent node (LLM with tool-calling + content compression)
# ---------------------------------------------------------------------------


def create_agent_node(llm: BaseChatModel, tools: list[BaseTool]):
    """Return a node function that invokes the LLM with tool-calling.

    The system prompt is chosen dynamically based on ``execution_mode`` in state.
    Pre-loaded schema from the semantic engine is injected into the system prompt.
    """
    llm_with_tools = llm.bind_tools(tools)

    def agent(state: SOCGraphState, config: RunnableConfig) -> dict[str, Any]:
        mode = state.get("execution_mode", "auto")
        system_prompt = get_system_prompt(mode)

        memory_ctx = state.get("memory_context", "")
        if memory_ctx:
            system_prompt += f"\n\n<memory_context>\n{memory_ctx}\n</memory_context>"

        messages = list(state["messages"])

        # Always set the system message to match current mode
        if messages and isinstance(messages[0], SystemMessage):
            messages[0] = SystemMessage(content=system_prompt)
        else:
            messages = [SystemMessage(content=system_prompt)] + messages

        messages = compress_user_messages(messages, llm, config)
        messages = compress_history(messages, llm, config)

        response = llm_with_tools.invoke(messages, config)
        # Strip chain-of-thought blocks so they don't accumulate in history
        # and inflate token counts on every subsequent LLM call.
        if isinstance(response.content, str):
            clean = _strip_thinking_blocks(response.content)
            if clean != response.content:
                response = response.model_copy(update={"content": clean})
        # step_count uses the _add_int reducer — returning 1 increments it by 1.
        return {"messages": [response], "step_count": 1}

    return agent


# ---------------------------------------------------------------------------
# Result extraction node
# ---------------------------------------------------------------------------


def extract_result(state: SOCGraphState) -> dict[str, Any]:
    """Extract structured data (steps, SQL) from the message history."""
    steps: list[dict] = []
    generated_sql: str | None = None

    for msg in state["messages"]:
        if isinstance(msg, AIMessage) and msg.tool_calls:
            for tc in msg.tool_calls:
                steps.append({
                    "tool_name": tc["name"],
                    "tool_input": _tool_input_to_str(tc.get("args", {})),
                    "tool_output": "",
                })
                if tc["name"] == "execute_sql_query":
                    generated_sql = _tool_input_to_str(tc.get("args", {}))

        if hasattr(msg, "name") and hasattr(msg, "content") and steps:
            for step in reversed(steps):
                if step["tool_name"] == getattr(msg, "name", None) and not step["tool_output"]:
                    step["tool_output"] = msg.content if isinstance(msg.content, str) else str(msg.content)
                    break

    mode = state.get("execution_mode", "auto")
    if mode == "human_approval" and generated_sql is None:
        last_ai = _last_ai_text(state)
        if last_ai:
            generated_sql = _extract_sql_from_text(last_ai)

    return {"steps": steps, "generated_sql": generated_sql}


# ---------------------------------------------------------------------------
# Human approval node (interrupt/resume)
# ---------------------------------------------------------------------------


def human_approval_node(state: SOCGraphState) -> dict[str, Any]:
    """Pause graph execution for human approval of SQL execution.

    Uses the Agent Inbox interrupt format so the chat-ui can render
    approve/reject buttons natively. Also supports the legacy format
    from the old /api/v1/chat/approve endpoint.
    """
    last_msg = state["messages"][-1]
    tool_call = last_msg.tool_calls[0]
    sql = tool_call["args"].get("query", "")

    # --- PAUSE: Agent Inbox interrupt format ---
    decision = interrupt({
        "action_requests": [
            {
                "name": tool_call["name"],
                "args": tool_call["args"],
            }
        ],
        "review_configs": [
            {
                "action_name": tool_call["name"],
                "allowed_decisions": ["approve", "reject", "edit"],
            }
        ],
    })

    # --- RESUME: handle both new chat-ui format and legacy API format ---
    approved = False
    reason = "No reason provided"

    if isinstance(decision, dict) and "decisions" in decision:
        # Agent Inbox format: {"decisions": [{"type": "approve"} | {"type": "reject", "message": "..."}]}
        decisions = decision["decisions"]
        if decisions and isinstance(decisions[0], dict):
            d = decisions[0]
            approved = d.get("type") == "approve"
            if d.get("type") == "edit":
                approved = True
            if not approved:
                reason = d.get("message", reason)
    elif isinstance(decision, list):
        # Alternate list format: [{"type": "approve"}]
        if decision and isinstance(decision[0], dict):
            d = decision[0]
            approved = d.get("type") in ("accept", "approve")
            if not approved:
                reason = d.get("args", {}).get("reason", d.get("message", reason))
    elif isinstance(decision, dict):
        if "approved" in decision:
            # Legacy format: {"approved": bool, "reason": "..."}
            approved = decision.get("approved", False)
            reason = decision.get("reason", reason)
        elif "type" in decision:
            approved = decision.get("type") in ("accept", "approve")
            if not approved:
                reason = decision.get("args", {}).get("reason", decision.get("message", reason))

    if approved:
        return {}

    return {
        "messages": [
            ToolMessage(
                content=(
                    f"SQL query was REJECTED by the analyst. "
                    f"Reason: {reason}. "
                    f"Please generate a different SQL query or approach."
                ),
                tool_call_id=tool_call["id"],
                name=tool_call["name"],
            )
        ]
    }


# ---------------------------------------------------------------------------
# Force-finalize node
# ---------------------------------------------------------------------------


def create_force_finalize_node(llm: BaseChatModel):
    """Return a node that forces the LLM to produce a final answer immediately.

    Invoked when ``should_continue`` detects the agent has reached
    ``MAX_AGENT_STEPS``.  The LLM is called **without tools** so it cannot
    issue further tool calls, and a mandatory finalization instruction is
    appended to the message history.
    """

    def force_finalize(state: SOCGraphState, config: RunnableConfig) -> dict[str, Any]:
        messages = list(state["messages"])

        # Keep a recent window to avoid context overflow at step limit.
        # Always preserve the system message (first message if present).
        system_msgs = [m for m in messages if isinstance(m, SystemMessage)]
        non_system = [m for m in messages if not isinstance(m, SystemMessage)]
        recent = non_system[-30:]  # last 30 non-system messages
        trimmed = system_msgs[:1] + recent

        # Append the finalization directive as a HumanMessage so the model
        # clearly understands it must respond, not call tools.
        trimmed = trimmed + [HumanMessage(content=FORCE_FINALIZE_PROMPT)]

        response = llm.invoke(trimmed, config)

        # Strip reasoning blocks — we only want the clean final answer.
        if isinstance(response.content, str):
            clean = _strip_thinking_blocks(response.content)
            if clean != response.content:
                response = response.model_copy(update={"content": clean})

        logger.info("force_finalize produced answer (%d chars)", len(response.content or ""))
        return {"messages": [response]}

    return force_finalize


# ---------------------------------------------------------------------------
# Edge functions
# ---------------------------------------------------------------------------


def route_by_intent(state: SOCGraphState) -> Literal["respond_non_query", "retrieve_memory"]:
    """Route based on classified intent."""
    if state.get("intent") == Intent.SOC_QUERY.value:
        return "retrieve_memory"
    return "respond_non_query"


def should_continue(
    state: SOCGraphState,
) -> Literal["tools", "human_approval", "extract_result", "force_finalize"]:
    """Decide whether to call tools, request human approval, or finish.

    Proactively routes to ``force_finalize`` when the agent has been invoked
    ``MAX_AGENT_STEPS`` times so the LLM can synthesise a final answer from
    accumulated context before the graph recursion limit is hit.
    """
    last_msg = state["messages"][-1]
    if isinstance(last_msg, AIMessage) and last_msg.tool_calls:
        # Guard: proactively finalize instead of running more tools.
        if state.get("step_count", 0) >= MAX_AGENT_STEPS:
            logger.warning(
                "Step limit reached (%d/%d) — routing to force_finalize",
                state.get("step_count", 0),
                MAX_AGENT_STEPS,
            )
            return "force_finalize"

        tool_name = last_msg.tool_calls[0]["name"]
        mode = state.get("execution_mode", "auto")

        if tool_name == "execute_sql_query" and mode == "human_approval":
            return "human_approval"

        return "tools"
    return "extract_result"


def route_after_approval(state: SOCGraphState) -> Literal["tools", "agent"]:
    """Route after the human approval node.

    * If approved — last message is still the ``AIMessage`` with tool_calls → tools
    * If rejected — a ``ToolMessage`` was injected → agent replans
    """
    last_msg = state["messages"][-1]
    if isinstance(last_msg, ToolMessage):
        return "agent"
    return "tools"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _last_human_text(state: SOCGraphState) -> str:
    for msg in reversed(state["messages"]):
        if isinstance(msg, HumanMessage):
            return msg.content if isinstance(msg.content, str) else str(msg.content)
    return ""


def _last_ai_text(state: SOCGraphState) -> str:
    for msg in reversed(state["messages"]):
        if isinstance(msg, AIMessage) and isinstance(msg.content, str) and msg.content.strip():
            return msg.content
    return ""


def _tool_input_to_str(args: dict | str) -> str:
    if isinstance(args, str):
        return args
    return args.get("query", args.get("input", str(args)))


def _extract_sql_from_text(text: str) -> str | None:
    if not text:
        return None
    match = re.search(
        r"```(?:sql)?\s*\n?(SELECT.*?)```", text, re.DOTALL | re.IGNORECASE
    )
    if match:
        return match.group(1).strip()
    match = re.search(r"(SELECT\b.+?)(?:\n\n|$)", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return None
