"""Build the SOC LangGraph."""

from __future__ import annotations

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph
from langgraph.prebuilt import ToolNode

from src.pipelines.generation.memory_nodes import create_retrieve_memory_node, create_save_memory_node
from src.providers.memory.service import MemoryService
from src.pipelines.common import ToolRegistry
from src.pipelines.generation.nodes import (
    create_agent_node,
    create_classify_intent_node,
    create_force_finalize_node,
    extract_result,
    human_approval_node,
    respond_non_query,
    route_after_approval,
    route_by_intent,
    should_continue,
)
from src.pipelines.generation.state import SOCGraphState
from src.pipelines.generation.utils.summarizer import create_summarize_tool_outputs_node


def build_graph(
    llm: BaseChatModel,
    registry: ToolRegistry,
    memory_service: MemoryService | None = None,
    *,
    checkpointer=None,
):
    """Construct and compile the SOC agent graph.

    Parameters
    ----------
    llm:
        Chat model instance (e.g. ``ChatBedrock``).
    registry:
        Tool registry containing all registered tools with metadata.
    memory_service:
        Optional MemoryService for long-term memory retrieval/saving.
    checkpointer:
        LangGraph checkpointer for interrupt/resume support.
        Defaults to an in-memory ``MemorySaver``.

    Returns
    -------
    Compiled LangGraph ready for ``.invoke()``.
    """
    tools = registry.get_all_tools()

    if memory_service is None:
        memory_service = MemoryService(enabled=False)

    if checkpointer is None:
        checkpointer = MemorySaver()

    graph = StateGraph(SOCGraphState)

    # --- nodes ---
    graph.add_node("classify_intent", create_classify_intent_node(llm))
    graph.add_node("respond_non_query", respond_non_query)
    graph.add_node("retrieve_memory", create_retrieve_memory_node(memory_service))
    graph.add_node("agent", create_agent_node(llm, tools))
    graph.add_node("tools", ToolNode(tools))
    graph.add_node("summarize", create_summarize_tool_outputs_node(llm, registry))
    graph.add_node("human_approval", human_approval_node)
    graph.add_node("force_finalize", create_force_finalize_node(llm))
    graph.add_node("extract_result", extract_result)
    graph.add_node("save_memory", create_save_memory_node(memory_service))

    # --- edges ---
    graph.set_entry_point("classify_intent")
    graph.add_conditional_edges("classify_intent", route_by_intent)
    graph.add_edge("respond_non_query", END)
    graph.add_edge("retrieve_memory", "agent")
    graph.add_conditional_edges("agent", should_continue)
    graph.add_conditional_edges("human_approval", route_after_approval)
    graph.add_edge("tools", "summarize")
    graph.add_edge("summarize", "agent")
    graph.add_edge("force_finalize", "extract_result")
    graph.add_edge("extract_result", "save_memory")
    graph.add_edge("save_memory", END)

    return graph.compile(checkpointer=checkpointer)
