"""MCP server registry.

Connects to external MCP servers, discovers their tools via the MCP protocol,
wraps each as a LangChain ``BaseTool``, and bulk-registers them into a
``ToolRegistry``.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from fastmcp import Client
from langchain_core.tools import BaseTool, StructuredTool

from src.pipelines.common import ToolRegistry

_DEFAULT_MODES = frozenset({"auto", "human_approval", "approved"})

logger = logging.getLogger(__name__)


@dataclass
class MCPServerEntry:
    """Configuration for a single MCP server."""

    name: str
    url: str  # e.g. "http://127.0.0.1:9000/sse"
    tool_config: dict[str, dict[str, Any]] = field(default_factory=dict)


def _run_async(coro):
    """Run a coroutine, handling both sync and async calling contexts."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop and loop.is_running():
        # We're inside an async context (e.g. FastAPI lifespan) — run in a new thread
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(asyncio.run, coro)
            return future.result(timeout=30)
    else:
        return asyncio.run(coro)


def _extract_text(result) -> str:
    """Extract plain text from any MCP call_tool result shape."""
    if hasattr(result, "content"):
        items = result.content
    elif isinstance(result, list):
        items = result
    elif isinstance(result, str):
        return result
    else:
        return str(result)

    parts = []
    for item in items:
        if hasattr(item, "text"):
            parts.append(item.text)
        elif isinstance(item, dict) and "text" in item:
            parts.append(item["text"])
        else:
            parts.append(str(item))
    return "\n".join(parts)


def _make_mcp_tool(server_url: str, tool_name: str, tool_description: str, input_schema: dict | None = None) -> BaseTool:
    """Create a LangChain tool that calls an MCP tool over the wire.

    Supports both no-arg tools (e.g. lookup_data_dictionary) and single/multi-arg
    tools (e.g. execute_sql_query(query: str)).
    """
    from langchain_core.tools import tool as tool_decorator

    # Determine expected parameter names from MCP schema
    param_names: list[str] = []
    if input_schema and "properties" in input_schema:
        param_names = list(input_schema["properties"].keys())

    if not param_names:
        # No-arg tool
        @tool_decorator
        def _no_arg_tool() -> str:
            """MCP tool (no args)."""
            async def _call():
                async with Client(server_url) as client:
                    result = await client.call_tool(tool_name, {})
                    return _extract_text(result)

            return _run_async(_call())

        _no_arg_tool.name = tool_name
        _no_arg_tool.description = tool_description
        return _no_arg_tool

    elif len(param_names) == 1:
        arg_name = param_names[0]

        @tool_decorator
        def _single_arg_tool(query: str) -> str:
            """MCP tool (single arg)."""
            async def _call():
                async with Client(server_url) as client:
                    result = await client.call_tool(tool_name, {arg_name: query})
                    return _extract_text(result)

            return _run_async(_call())

        _single_arg_tool.name = tool_name
        _single_arg_tool.description = tool_description
        return _single_arg_tool

    else:
        # Multi-arg tool — use StructuredTool with kwargs
        def _invoke_multi(**kwargs) -> str:
            async def _call():
                async with Client(server_url) as client:
                    result = await client.call_tool(tool_name, kwargs)
                    return _extract_text(result)

            return _run_async(_call())

        return StructuredTool.from_function(
            func=_invoke_multi,
            name=tool_name,
            description=tool_description,
        )


class MCPRegistry:
    """Registry of external MCP servers.

    Usage::

        mcp_reg = MCPRegistry()
        mcp_reg.register_server("soc_data", "http://127.0.0.1:9000/sse")
        mcp_reg.discover_and_register(tool_registry)
    """

    def __init__(self) -> None:
        self._servers: dict[str, MCPServerEntry] = {}

    def register_server(
        self,
        name: str,
        url: str,
        tool_config: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        self._servers[name] = MCPServerEntry(
            name=name,
            url=url,
            tool_config=tool_config or {},
        )

    def discover_and_register(self, tool_registry: ToolRegistry) -> None:
        """Connect to every registered MCP server, list tools, wrap and register."""
        for entry in self._servers.values():
            try:
                self._discover_server(entry, tool_registry)
            except Exception as exc:
                logger.error(
                    "Failed to discover tools from MCP server '%s' at %s: %s",
                    entry.name,
                    entry.url,
                    exc,
                )

    def _discover_server(
        self,
        entry: MCPServerEntry,
        tool_registry: ToolRegistry,
    ) -> None:
        async def _list():
            async with Client(entry.url) as client:
                return await client.list_tools()

        tools = _run_async(_list())

        for mcp_tool in tools:
            name = mcp_tool.name if hasattr(mcp_tool, "name") else str(mcp_tool)
            desc = getattr(mcp_tool, "description", "") or f"MCP tool '{name}' from server '{entry.name}'"
            input_schema = getattr(mcp_tool, "inputSchema", None) or getattr(mcp_tool, "input_schema", None)

            lc_tool = _make_mcp_tool(entry.url, name, desc, input_schema=input_schema)

            overrides = entry.tool_config.get(name, {})
            summarizable = overrides.get("summarizable", True)
            modes = frozenset(overrides.get("available_modes", _DEFAULT_MODES))

            tool_registry.register(
                lc_tool,
                summarizable=summarizable,
                available_modes=modes,
            )
            logger.info(
                "Registered MCP tool '%s' from server '%s' (summarizable=%s, modes=%s)",
                name,
                entry.name,
                summarizable,
                modes,
            )
