"""Summarization utilities for the SOC LangGraph.

Handles three kinds of content compression:
1. Tool outputs  — per-message, respects ``ToolRegistry.is_summarizable``
2. User messages — per-message, any HumanMessage whose content is too long
3. Chat history  — when accumulated messages exceed the history threshold,
                   older turns are collapsed into a single summary
"""

from __future__ import annotations

import logging
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig

from src.pipelines.common import ToolRegistry
from src.pipelines.generation.state import SOCGraphState

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Thresholds
# ---------------------------------------------------------------------------

CONTENT_TOKEN_THRESHOLD = 2_500     # ~3.2k chars — per individual tool output / user message
HISTORY_TOKEN_THRESHOLD = 1_500   # ~16k chars — total conversation triggers compression


# ---------------------------------------------------------------------------
# Token estimation
# ---------------------------------------------------------------------------


def estimate_tokens(text: str) -> int:
    """Cheap heuristic: ~4 chars per token (works for English/Vietnamese/SQL mix)."""
    return len(text) // 4


# ---------------------------------------------------------------------------
# Core summarisation helper
# ---------------------------------------------------------------------------

_SUMMARIZE_PROMPT = (
    "Summarize the following content concisely. You MUST preserve:\n"
    "- All proper nouns, identifiers, column names, table names, and constants\n"
    "- All specific data values (strings, enums, status codes)\n"
    "- Schema information (field types, relationships)\n"
    "- Any patterns or findings relevant to the analysis\n"
    "Do NOT generalize specific values into vague descriptions.\n\n{content}"
)


def _summarize(llm: BaseChatModel, content: str, hint: str = "", config: RunnableConfig | None = None) -> str:
    """Call the LLM to produce a shorter version of *content*."""
    prompt = _SUMMARIZE_PROMPT.format(content=content)
    if hint:
        prompt = f"Context: {hint}\n\n{prompt}"
    invoke_kwargs = {"config": config} if config is not None else {}
    response = llm.invoke([HumanMessage(content=prompt)], **invoke_kwargs)
    text = response.content if isinstance(response.content, str) else str(response.content)
    logger.info(
        "Summarized %d tokens → %d tokens",
        estimate_tokens(content),
        estimate_tokens(text),
    )
    return text


# ---------------------------------------------------------------------------
# 1.  Summarize oversized tool outputs  (graph node)
# ---------------------------------------------------------------------------


def create_summarize_tool_outputs_node(
    llm: BaseChatModel,
    registry: ToolRegistry,
):
    """Return a graph node that summarizes oversized tool-output messages."""

    def summarize_tool_outputs(state: SOCGraphState, config: RunnableConfig) -> dict[str, Any]:
        replacements: list[ToolMessage] = []

        for msg in state["messages"]:
            if not isinstance(msg, ToolMessage):
                continue
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            if estimate_tokens(content) <= CONTENT_TOKEN_THRESHOLD:
                continue
            if not registry.is_summarizable(msg.name or ""):
                continue

            summary = _summarize(llm, content, hint=f"Output of tool '{msg.name}'", config=config)
            replacements.append(
                ToolMessage(
                    content=summary,
                    tool_call_id=msg.tool_call_id,
                    name=msg.name,
                    id=msg.id,  # same id → add_messages replaces, not appends
                )
            )

        if replacements:
            return {"messages": replacements}
        return {}

    return summarize_tool_outputs


# ---------------------------------------------------------------------------
# 2.  Compress individual user messages
# ---------------------------------------------------------------------------


def compress_user_messages(
    messages: list[BaseMessage],
    llm: BaseChatModel,
    config: RunnableConfig | None = None,
) -> list[BaseMessage]:
    """Summarize any HumanMessage whose content exceeds the threshold."""
    result: list[BaseMessage] = []
    for msg in messages:
        if (
            isinstance(msg, HumanMessage)
            and isinstance(msg.content, str)
            and estimate_tokens(msg.content) > CONTENT_TOKEN_THRESHOLD
        ):
            summary = _summarize(llm, msg.content, hint="User message", config=config)
            result.append(HumanMessage(content=summary))
        else:
            result.append(msg)
    return result


# ---------------------------------------------------------------------------
# 3.  Compress accumulated history
# ---------------------------------------------------------------------------

_KEEP_RECENT = 4


def compress_history(
    messages: list[BaseMessage],
    llm: BaseChatModel,
    config: RunnableConfig | None = None,
) -> list[BaseMessage]:
    """Drop old messages when total tokens exceed the threshold.

    Keeps only SystemMessage + the last ``_KEEP_RECENT`` messages.
    Individual recent messages that exceed CONTENT_TOKEN_THRESHOLD are
    summarized to stay compact.
    """
    total = sum(
        estimate_tokens(m.content if isinstance(m.content, str) else str(m.content))
        for m in messages
    )
    if total <= HISTORY_TOKEN_THRESHOLD:
        return messages

    system_msgs: list[BaseMessage] = []
    rest = messages
    if rest and isinstance(rest[0], SystemMessage):
        system_msgs = [rest[0]]
        rest = rest[1:]

    if len(rest) <= _KEEP_RECENT:
        return messages

    old = rest[:-_KEEP_RECENT]
    recent = list(rest[-_KEEP_RECENT:])

    # Some models (e.g. Qwen3) require at least one user-role message in every
    # completion request. If history compression dropped all HumanMessages from
    # the recent window, restore the last one from the dropped portion.
    if not any(isinstance(m, HumanMessage) for m in recent):
        last_human = next((m for m in reversed(old) if isinstance(m, HumanMessage)), None)
        if last_human is not None:
            recent = [last_human] + recent

    logger.info(
        "Dropping %d old messages (%d tokens), keeping %d recent",
        len(old),
        sum(estimate_tokens(m.content if isinstance(m.content, str) else str(m.content)) for m in old),
        len(recent),
    )

    compressed_recent: list[BaseMessage] = []
    for msg in recent:
        content = msg.content if isinstance(msg.content, str) else str(msg.content)
        if estimate_tokens(content) > CONTENT_TOKEN_THRESHOLD:
            summary = _summarize(llm, content, hint=type(msg).__name__, config=config)
            compressed_recent.append(msg.__class__(content=summary, id=msg.id))
        else:
            compressed_recent.append(msg)

    return system_msgs + compressed_recent
