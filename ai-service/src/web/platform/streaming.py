"""SSE streaming logic for LangGraph Platform API compatibility."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any, AsyncGenerator

from langgraph.types import Command

from src.web.platform.serializers import serialize_state_values
from src.web.platform.thread_store import ThreadStore
from src.web.tracing import _thread_trace_map, make_langfuse_handler

logger = logging.getLogger(__name__)


def format_sse(event: str, data: Any) -> str:
    """Format an SSE event string."""
    if data is None:
        return f"event: {event}\ndata: {{}}\n\n"
    data_str = json.dumps(data, default=str)
    return f"event: {event}\ndata: {data_str}\n\n"


async def stream_graph_run(
    graph: Any,
    input_data: dict | None,
    command: dict | None,
    config: dict,
    thread_store: ThreadStore,
    thread_id: str,
) -> AsyncGenerator[str, None]:
    """Generate SSE events from graph execution."""
    run_id = str(uuid.uuid4())
    yield format_sse("metadata", {"run_id": run_id})

    if command and "resume" in command:
        graph_input = Command(resume=command["resume"])
    elif command and "goto" in command:
        graph_input = Command(goto=command["goto"])
    elif input_data:
        from src.web.platform.serializers import deserialize_messages
        messages = deserialize_messages(input_data.get("messages", []))

        context = input_data.get("context") or {}
        execution_mode = context.get("execution_mode", "human_approval")

        existing_state = None
        try:
            snapshot = graph.get_state(config)
            if snapshot and snapshot.values:
                existing_state = snapshot.values
        except Exception:
            pass

        if existing_state and existing_state.get("messages"):
            graph_input = {"messages": messages, "intent": "", "generated_sql": None, "steps": [], "execution_mode": execution_mode}
        else:
            graph_input = {
                "messages": messages,
                "intent": "",
                "execution_mode": execution_mode,
                "generated_sql": None,
                "steps": [],
            }
    else:
        graph_input = None

    # Inject Langfuse tracing callbacks.
    # For resume calls, reuse the trace opened by the initial run so the full
    # human-approval flow (generate SQL -> approve -> execute -> analyse)
    # appears as one trace in Langfuse.
    is_resume = bool(command and "resume" in command)
    stored_trace_id = _thread_trace_map.get(thread_id) if is_resume else None
    handler = make_langfuse_handler(trace_id=stored_trace_id)
    if handler is not None:
        config = {**config, "callbacks": [handler]}

    try:
        thread_store.update_status(thread_id, "busy")

        async for chunk in graph.astream(
            graph_input,
            config=config,
            stream_mode="values",
        ):
            serialized = serialize_state_values(chunk)
            if not serialized:
                continue
            yield format_sse("values", serialized)

        snapshot = graph.get_state(config)
        if snapshot and snapshot.next:
            # Graph paused at interrupt (human_approval): store trace_id so the
            # resume call can continue the same Langfuse trace.
            thread_store.update_status(thread_id, "interrupted")
            if handler is not None and getattr(handler, "last_trace_id", None):
                _thread_trace_map[thread_id] = handler.last_trace_id
        else:
            thread_store.update_status(thread_id, "idle")
            _thread_trace_map.pop(thread_id, None)

    except Exception as e:
        logger.error("Stream error (thread=%s): %s", thread_id, e)
        thread_store.update_status(thread_id, "error")
        _thread_trace_map.pop(thread_id, None)
        yield format_sse("error", {"message": str(e)})

    yield format_sse("end", None)
