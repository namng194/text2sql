import pytest
from unittest.mock import patch, MagicMock, AsyncMock
import os

# Enable tracing for this test module before any src imports
os.environ["DEBUG_MODE"] = "true"
os.environ["LANGFUSE_PUBLIC_KEY"] = "pk-test"
os.environ["LANGFUSE_SECRET_KEY"] = "sk-test"
os.environ["LANGFUSE_BASE_URL"] = "http://langfuse-web:3000"

import src.web.v1.services.chat as chat_service


def _make_mock_snapshot(next_nodes=None):
    snapshot = MagicMock()
    snapshot.values = {
        "intent": "soc_query",
        "steps": [],
        "generated_sql": None,
        "messages": [],
    }
    snapshot.next = next_nodes or []
    snapshot.tasks = []
    return snapshot


@pytest.mark.asyncio
async def test_run_chat_attaches_langfuse_callback():
    """LangfuseCallbackHandler is created and passed as a callback to the graph."""
    mock_handler = MagicMock()
    mock_handler.last_trace_id = "trace-abc"

    mock_graph = MagicMock()
    mock_graph.ainvoke = AsyncMock(return_value=None)
    mock_graph.aget_state = AsyncMock(return_value=_make_mock_snapshot())

    with patch("langfuse.langchain.CallbackHandler", return_value=mock_handler) as mock_cb_cls:
        result = await chat_service.run_chat(
            message="test message",
            execution_mode="auto",
            conversation_history=[],
            graph=mock_graph,
        )

    # CallbackHandler must be instantiated without a trace_context (new trace)
    mock_cb_cls.assert_called_once_with(trace_context=None)
    # The handler must have been passed to ainvoke via config["callbacks"]
    # ainvoke is called as: ainvoke(state_dict, config=config)
    call = mock_graph.ainvoke.call_args
    config = call.kwargs.get("config") or (call.args[1] if len(call.args) > 1 else {})
    assert mock_handler in config.get("callbacks", [])
    assert result is not None


@pytest.mark.asyncio
async def test_run_approve_reuses_trace_id():
    """run_approve creates CallbackHandler with the trace_id stored by run_chat."""
    done_snapshot = _make_mock_snapshot()

    mock_graph = MagicMock()
    mock_graph.ainvoke = AsyncMock(return_value=None)
    mock_graph.aget_state = AsyncMock(return_value=done_snapshot)

    # Ensure a clean state
    chat_service._thread_trace_map.clear()

    # Simulate a thread_id that was left in the map by run_chat (human_approval paused)
    fake_thread_id = "thread-test-123"
    chat_service._thread_trace_map[fake_thread_id] = "trace-xyz"

    approve_handler = MagicMock()
    approve_handler.last_trace_id = None

    with patch("langfuse.langchain.CallbackHandler", return_value=approve_handler) as mock_approve_cb:
        await chat_service.run_approve(
            thread_id=fake_thread_id,
            approved=True,
            graph=mock_graph,
        )

    # Must link approve step to the same trace from run_chat
    mock_approve_cb.assert_called_once_with(trace_context={"trace_id": "trace-xyz"})
    # Map entry must be cleaned up after completion
    assert fake_thread_id not in chat_service._thread_trace_map
