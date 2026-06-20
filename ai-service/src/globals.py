"""Service container — dependency injection via a plain dataclass.

Created once at startup (``create_service_container``) and threaded through
the application. No global singletons required.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from src.config import AppConfig, load_config
from src.core.agent import BaseAgent
from src.core.provider import LLMProvider
from src.pipelines.agents.nl_query.agent import NLQueryAgent
from src.pipelines.common import ToolRegistry
from src.providers.loader import get_provider
from src.providers.memory.config import MemoryConfig
from src.providers.memory.service import MemoryService
from src.providers.mcp.registry import MCPRegistry

logger = logging.getLogger(__name__)


@dataclass
class ServiceContainer:
    """Holds all application-level singletons."""

    config: AppConfig
    llm_provider: LLMProvider
    tool_registry: ToolRegistry
    mcp_registry: MCPRegistry
    memory_service: MemoryService
    agent: BaseAgent


def create_service_container(config: AppConfig | None = None) -> ServiceContainer:
    """Wire everything together and return a ready-to-use container."""
    if config is None:
        config = load_config()

    # LLM provider
    provider_name = config.llm_provider
    llm_cls = get_provider(provider_name)

    if provider_name == "openai_llm":
        llm_provider: LLMProvider = llm_cls(config.openai)
    else:
        llm_provider: LLMProvider = llm_cls(config.aws)

    # Tool registry — populated exclusively via MCP discovery
    tool_registry = ToolRegistry()
    mcp_registry = MCPRegistry()

    if config.mcp_servers:
        for srv in config.mcp_servers:
            mcp_registry.register_server(srv.name, srv.url, srv.tool_config)
        mcp_registry.discover_and_register(tool_registry)
    else:
        logger.warning(
            "No MCP_SERVERS configured — agent will have no tools. "
            "Set MCP_SERVERS env var to connect to an MCP server."
        )

    # Memory service (async init via event loop)
    memory_config = MemoryConfig(
        enabled=config.memory_enabled,
        falkordb_host=config.falkordb_host,
        falkordb_port=config.falkordb_port,
        graph_name=config.memory_graph_name,
        openai_api_base=config.openai.api_base,
        openai_api_key=config.openai.api_key,
        embedding_model=config.openai.model_name,
        embedding_dim=768,
    )

    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                memory_service = pool.submit(
                    asyncio.run, MemoryService.create(memory_config)
                ).result()
        else:
            memory_service = loop.run_until_complete(MemoryService.create(memory_config))
    except RuntimeError:
        memory_service = asyncio.run(MemoryService.create(memory_config))

    # Build the agent once with a shared checkpointer
    agent = NLQueryAgent()
    agent.build(
        llm_provider.get_chat_model(),
        tool_registry,
        memory_service,
    )

    logger.info(
        "ServiceContainer created — %d tools registered via MCP, memory=%s",
        len(tool_registry.list_entries()),
        "enabled" if memory_service.enabled else "disabled",
    )

    return ServiceContainer(
        config=config,
        llm_provider=llm_provider,
        tool_registry=tool_registry,
        mcp_registry=mcp_registry,
        memory_service=memory_service,
        agent=agent,
    )
