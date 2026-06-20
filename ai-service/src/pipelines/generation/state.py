"""Graph state definition for the SOC agentic workflow."""

import operator
from typing import Annotated

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict


def _add_int(current: int | None, delta: int) -> int:
    """Safe integer accumulator — handles None on first invocation."""
    return (current or 0) + delta


class SOCGraphState(TypedDict):
    """State flowing through the SOC LangGraph."""

    messages: Annotated[list[BaseMessage], add_messages]
    intent: str
    execution_mode: str
    generated_sql: str | None
    steps: list[dict]
    memory_context: str
    # Counts how many times the agent node has been invoked in this run.
    # Used by should_continue to proactively route to force_finalize before
    # the graph recursion limit is reached.
    step_count: Annotated[int, _add_int]
