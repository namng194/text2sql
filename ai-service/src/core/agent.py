"""Abstract base for all SOC agents (port / interface).

Every agent type in the platform must implement this interface. Keeping it in
``core/`` ensures that the rest of the codebase depends on the abstraction, not
on a concrete pipeline implementation.

Current implementations
-----------------------
- ``NLQueryAgent`` — natural language → SQL → analysis pipeline (SOC log queries)

Planned / future
-----------------
- Anomaly detection agent
- Threat intelligence agent
- Incident correlation agent
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from langchain_core.language_models import BaseChatModel


class BaseAgent(ABC):
    """Port that every SOC agent must implement.

    An agent encapsulates a compiled runnable pipeline (typically a LangGraph
    ``StateGraph``) together with its identity and the logic to build it.

    The ``build()`` / ``compiled_graph`` separation keeps construction explicit
    and testable: callers first wire up dependencies, then call ``build()``,
    then retrieve ``compiled_graph`` for invocation.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique, machine-readable identifier (e.g. ``"nl_query"``)."""

    @property
    @abstractmethod
    def description(self) -> str:
        """Human-readable description of this agent's capabilities."""

    @abstractmethod
    def build(
        self,
        llm: BaseChatModel,
        tool_registry: Any,
        memory_service: Any = None,
        *,
        checkpointer: Any = None,
    ) -> None:
        """Initialise and compile the agent pipeline.

        Parameters
        ----------
        llm:
            Chat model instance used inside the agent's graph nodes.
        tool_registry:
            ``ToolRegistry`` containing all tools available to this agent.
        memory_service:
            Optional long-term memory service (e.g. Graphiti + FalkorDB).
            ``None`` disables memory.
        checkpointer:
            LangGraph checkpointer for interrupt/resume support.
            When ``None`` an in-memory ``MemorySaver`` is used.
        """

    @property
    @abstractmethod
    def compiled_graph(self) -> Any:
        """Return the compiled runnable graph.

        Raises
        ------
        RuntimeError
            If ``build()`` has not been called yet.
        """
