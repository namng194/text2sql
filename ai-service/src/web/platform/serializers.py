"""Serializers for converting between LangChain messages and LangGraph Platform API format."""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage


def serialize_message(msg: BaseMessage) -> dict[str, Any]:
    """Serialize a LangChain message to LangGraph Platform API format."""
    base: dict[str, Any] = {
        "type": msg.type,
        "content": msg.content,
        "id": msg.id,
        "name": getattr(msg, "name", None),
        "additional_kwargs": msg.additional_kwargs,
        "response_metadata": getattr(msg, "response_metadata", {}),
    }
    if isinstance(msg, AIMessage):
        base["tool_calls"] = [
            {"name": tc["name"], "args": tc["args"], "id": tc["id"], "type": "tool_call"}
            for tc in msg.tool_calls
        ]
        base["invalid_tool_calls"] = getattr(msg, "invalid_tool_calls", [])
        base["usage_metadata"] = getattr(msg, "usage_metadata", None)
    if isinstance(msg, ToolMessage):
        base["tool_call_id"] = msg.tool_call_id
    return base


_INTERNAL_KEYS = {"__interrupt__"}


def serialize_state_values(values: dict) -> dict[str, Any]:
    """Convert graph state values to Platform API format (excludes SystemMessages)."""
    result: dict[str, Any] = {}
    for key, val in values.items():
        if key in _INTERNAL_KEYS:
            continue
        if key == "messages":
            result["messages"] = [
                serialize_message(m) for m in val
                if not isinstance(m, SystemMessage)
            ]
        else:
            result[key] = val
    return result


def deserialize_messages(raw_messages: list[dict]) -> list[BaseMessage]:
    """Convert Platform API message dicts to LangChain messages."""
    messages: list[BaseMessage] = []
    for msg in raw_messages:
        content = msg.get("content", "")
        if isinstance(content, list):
            text_parts = [
                block["text"] for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            content = "\n".join(text_parts) if text_parts else str(content)

        msg_type = msg.get("type", "human")
        msg_id = msg.get("id")

        if msg_type == "human":
            messages.append(HumanMessage(content=content, id=msg_id))
        elif msg_type == "ai":
            messages.append(AIMessage(content=content, id=msg_id))
        elif msg_type == "tool":
            messages.append(ToolMessage(
                content=content,
                tool_call_id=msg.get("tool_call_id", ""),
                name=msg.get("name", ""),
                id=msg_id,
            ))
        elif msg_type == "system":
            messages.append(SystemMessage(content=content, id=msg_id))

    return messages
