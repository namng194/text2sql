"""Tool registry for the SOC agentic workflow.

Provides a central, extensible registry where tools self-register with
metadata (summarization policy, available execution modes).  The graph
builder queries the registry instead of hardcoding tool lists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from langchain_core.tools import BaseTool


ALL_MODES = frozenset({"auto", "human_approval", "approved"})


@dataclass
class ToolEntry:
    """A registered tool with metadata."""

    tool: BaseTool
    summarizable: bool
    available_modes: frozenset[str] = field(default_factory=lambda: ALL_MODES)


class ToolRegistry:
    """Central tool registry.

    Usage::

        registry = ToolRegistry()
        registry.register(my_tool, summarizable=True, available_modes={"auto", "approved"})
        tools = registry.get_tools("auto")
    """

    def __init__(self) -> None:
        self._entries: dict[str, ToolEntry] = {}

    def register(
        self,
        tool: BaseTool,
        *,
        summarizable: bool = True,
        available_modes: Sequence[str] | frozenset[str] = ALL_MODES,
    ) -> None:
        """Register a tool with its metadata."""
        modes = frozenset(available_modes) if not isinstance(available_modes, frozenset) else available_modes
        self._entries[tool.name] = ToolEntry(
            tool=tool,
            summarizable=summarizable,
            available_modes=modes,
        )

    def get_tools(self, mode: str) -> list[BaseTool]:
        """Return tools available for the given execution mode."""
        return [
            entry.tool
            for entry in self._entries.values()
            if mode in entry.available_modes
        ]

    def get_all_tools(self) -> list[BaseTool]:
        """Return all registered tools regardless of mode."""
        return [entry.tool for entry in self._entries.values()]

    def is_summarizable(self, tool_name: str) -> bool:
        """Check whether a tool's output may be summarized.

        Returns ``True`` for unknown tools (safe default).
        """
        entry = self._entries.get(tool_name)
        if entry is None:
            return True
        return entry.summarizable

    def list_entries(self) -> list[ToolEntry]:
        """Return all registered entries (for debugging / introspection)."""
        return list(self._entries.values())
