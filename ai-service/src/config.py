"""Application configuration loaded from environment variables."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

GRAPH_RECURSION_LIMIT = 50

# Maximum number of agent-node invocations before the graph proactively routes
# to the force_finalize node so the LLM can synthesise a final answer from
# accumulated context.  Must be well below GRAPH_RECURSION_LIMIT.
# With 3 graph steps per loop (agent + tools + summarize), 12 agent calls
# consume at most ~40 steps out of 50, leaving headroom.
MAX_AGENT_STEPS = 12


@dataclass(frozen=True)
class AWSConfig:
    region: str
    model_id: str
    access_key_id: str
    secret_access_key: str
    session_token: str


@dataclass(frozen=True)
class OpenAIConfig:
    api_base: str
    api_key: str
    model_name: str


@dataclass(frozen=True)
class MCPServerConfig:
    """Configuration for an external MCP server to discover tools from."""

    name: str
    url: str
    tool_config: dict = field(default_factory=dict)


@dataclass(frozen=True)
class AppConfig:
    aws: AWSConfig
    openai: OpenAIConfig
    llm_provider: str  # "bedrock_llm" | "openai_llm"
    mcp_servers: list[MCPServerConfig]
    execution_mode: str  # "auto" | "human_approval"
    max_query_rows: int
    log_level: str
    api_port: int = 8000
    memory_enabled: bool = False
    falkordb_host: str = "falkordb"
    falkordb_port: int = 6379
    memory_graph_name: str = "soc_memory"


def load_config() -> AppConfig:
    """Load configuration from environment variables."""
    return AppConfig(
        aws=AWSConfig(
            region=os.getenv("AWS_REGION", "ap-southeast-1"),
            model_id=os.getenv("AWS_MODEL_ID", "anthropic.claude-3-5-sonnet-20240620-v1:0"),
            access_key_id=os.getenv("AWS_ACCESS_KEY_ID", ""),
            secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", ""),
            session_token=os.getenv("AWS_SESSION_TOKEN", ""),
        ),
        openai=OpenAIConfig(
            api_base=os.getenv("OPENAI_API_BASE", "http://localhost:11434/v1"),
            api_key=os.getenv("OPENAI_API_KEY", "no-key"),
            model_name=os.getenv("OPENAI_MODEL_NAME", "llama3"),
        ),
        llm_provider=os.getenv("LLM_PROVIDER", "bedrock_llm"),
        mcp_servers=_load_mcp_servers(),
        execution_mode=os.getenv("DEFAULT_EXECUTION_MODE", "human_approval"),
        max_query_rows=int(os.getenv("MAX_QUERY_ROWS", "100")),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        api_port=int(os.getenv("API_PORT", "8000")),
        memory_enabled=os.getenv("MEMORY_ENABLED", "false").lower() in ("true", "1", "yes"),
        falkordb_host=os.getenv("FALKORDB_HOST", "falkordb"),
        falkordb_port=int(os.getenv("FALKORDB_PORT", "6379")),
        memory_graph_name=os.getenv("MEMORY_GRAPH_NAME", "soc_memory"),
    )


def _load_mcp_servers() -> list[MCPServerConfig]:
    """Load external MCP server list from MCP_SERVERS env var (JSON array)."""
    raw = os.getenv("MCP_SERVERS", "")
    if not raw.strip():
        return []
    try:
        entries = json.loads(raw)
        return [
            MCPServerConfig(
                name=e["name"],
                url=e["url"],
                tool_config=e.get("tool_config", {}),
            )
            for e in entries
        ]
    except (json.JSONDecodeError, KeyError, TypeError):
        return []
