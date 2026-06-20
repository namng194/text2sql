"""LangGraph nodes for memory retrieval and saving."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage

from src.providers.memory.service import MemoryService

logger = logging.getLogger(__name__)


def _last_human_text(state: dict) -> str:
    """Extract the text from the most recent HumanMessage."""
    for msg in reversed(state.get("messages", [])):
        if isinstance(msg, HumanMessage):
            return msg.content if isinstance(msg.content, str) else str(msg.content)
    return ""


def create_retrieve_memory_node(memory_service: MemoryService):
    """Return a graph node that retrieves relevant memory context."""

    async def retrieve_memory(state: dict) -> dict[str, Any]:
        if not memory_service.enabled:
            return {"memory_context": ""}
        query = _last_human_text(state)
        if not query:
            return {"memory_context": ""}
        context = await memory_service.retrieve(query)
        if context:
            logger.info("Memory context retrieved (%d chars)", len(context))
        return {"memory_context": context}

    return retrieve_memory


def create_save_memory_node(memory_service: MemoryService):
    """Return a graph node that saves interaction to memory (fire-and-forget)."""

    async def save_memory(state: dict) -> dict[str, Any]:
        if not memory_service.enabled:
            return {}

        question = _last_human_text(state)
        if not question:
            return {}

        sql = state.get("generated_sql")
        steps = state.get("steps", [])

        success = True
        error = ""
        for step in steps:
            if step.get("tool_output") and "error" in str(step.get("tool_output", "")).lower():
                success = False
                error = str(step.get("tool_output", ""))[:500]
                break

        last_ai_text = ""
        for msg in reversed(state.get("messages", [])):
            if isinstance(msg, AIMessage) and not msg.tool_calls:
                last_ai_text = msg.content if isinstance(msg.content, str) else str(msg.content)
                break

        asyncio.create_task(
            memory_service.save(
                question=question,
                sql=sql,
                success=success,
                error=error,
                summary=last_ai_text[:1000],
            )
        )
        return {}

    return save_memory
