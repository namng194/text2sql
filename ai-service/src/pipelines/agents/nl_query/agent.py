"""Natural Language Query agent — NL → SQL → analysis pipeline for SOC log data.

Implements the :class:`~src.core.agent.BaseAgent` interface.

This agent:
1. Classifies the analyst's question (SOC query vs. greeting / out-of-scope).
2. Uses a ReAct loop to look up schema and generate Trino SQL.
3. Optionally pauses for human approval before executing the SQL.
4. Executes the query, summarises results, and produces a structured report.

The underlying pipeline (nodes, graph topology, prompts) lives in
``src.pipelines.generation``; this class owns construction and exposes the
compiled graph through the ``BaseAgent`` interface.
"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import MemorySaver

from src.core.agent import BaseAgent
from src.pipelines.generation.builder import build_graph


class NLQueryAgent(BaseAgent):
    """SOC agent that answers natural language questions by generating and
    executing Trino SQL against security log data.

    Usage::

        agent = NLQueryAgent()
        agent.build(llm, tool_registry, memory_service, checkpointer=checkpointer)
        graph = agent.compiled_graph          # hand to FastAPI / streaming layer
        await graph.ainvoke(state, config)
    """

    @property
    def name(self) -> str:
        return "nl_query"

    @property
    def description(self) -> str:
        return (
            "Natural language to SQL query agent for SOC log analysis. "
            "Classifies analyst intent, generates Trino SQL with optional human "
            "approval, executes the query, and produces a structured security report."
        )

    def build(
        self,
        llm: BaseChatModel,
        tool_registry: Any,
        memory_service: Any = None,
        *,
        checkpointer: Any = None,
    ) -> None:
        """Compile the LangGraph pipeline for this agent.

        Parameters
        ----------
        llm:
            Chat model instance (e.g. ``ChatBedrock``, ``ChatOpenAI``).
        tool_registry:
            ``ToolRegistry`` populated with MCP-discovered tools.
        memory_service:
            Optional ``MemoryService`` for long-term query memory.
        checkpointer:
            LangGraph checkpointer enabling interrupt/resume.
            Defaults to an in-memory ``MemorySaver`` when ``None``.
        """
        if checkpointer is None:
            checkpointer = MemorySaver()
        self._compiled_graph = build_graph(
            llm,
            tool_registry,
            memory_service,
            checkpointer=checkpointer,
        )

    @property
    def compiled_graph(self) -> Any:
        """Return the compiled LangGraph.

        Raises
        ------
        RuntimeError
            If ``build()`` has not been called.
        """
        if not hasattr(self, "_compiled_graph"):
            raise RuntimeError(
                f"Agent '{self.name}' has not been built. Call build() first."
            )
        return self._compiled_graph
