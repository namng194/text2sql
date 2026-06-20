# Natural Language Agent system.

A **LangGraph-powered** natural language interface for querying and analyzing. Database analysts ask questions in plain English or Vietnamese — the agent classifies intent, generates Trino SQL, executes queries, and produces structured security reports.

## 1. System Architecture

```mermaid
graph TB
    subgraph Presentation["Presentation Layer"]
        UI["Chat UI<br/>:3001"]
        API["FastAPI REST API<br/>:8000"]
    end

    subgraph Application["Application Layer (ai-service)"]
        Graph["LangGraph StateGraph"]
        Registry["ToolRegistry"]
        Summarizer["Summarizer"]
        MCPReg["MCPRegistry<br/>(tool discovery)"]

        subgraph GraphNodes["Graph Nodes"]
            Classify["classify_intent"]
            Agent["agent"]
            Tools["tool_node"]
            Summarize["summarize_tool_outputs"]
            HumanApproval["human_approval"]
            Extract["extract_result"]
            Respond["respond_non_query"]
        end
    end

    subgraph MCPLayer["MCP Server :9000"]
        MCPSrv["FastMCP (SSE transport)"]
        TrinoEng["TrinoEngine<br/>(SQLAlchemy + dynamic schema)"]
    end

    subgraph Infrastructure["Infrastructure Layer"]
        LLM["BedrockLLMProvider<br/>(Claude on AWS Bedrock)"]
    end

    subgraph Data["Data Layer"]
        Trino["Trino :8080"]
        PG["PostgreSQL :5432<br/>SOC Log Data"]
    end

    UI -->|HTTP| API
    API --> Graph
    Graph --> Registry
    Graph --> Summarizer

    Classify --> LLM
    Agent --> LLM
    Summarize --> LLM
    Tools -->|MCP call_tool| MCPSrv

    MCPReg -->|discover tools via SSE| MCPSrv
    MCPReg -->|register| Registry
    MCPSrv --> TrinoEng
    TrinoEng --> Trino
    Trino --> PG

    classDef presentation fill:#4A90D9,color:#fff,stroke:none
    classDef application fill:#7B68EE,color:#fff,stroke:none
    classDef mcp fill:#E67E22,color:#fff,stroke:none
    classDef infrastructure fill:#95A5A6,color:#fff,stroke:none
    classDef data fill:#27AE60,color:#fff,stroke:none

    class UI,API presentation
    class Graph,Registry,Summarizer,MCPReg,Classify,Agent,Tools,Summarize,HumanApproval,Extract,Respond application
    class MCPSrv,TrinoEng mcp
    class LLM infrastructure
    class Trino,PG data
```

## 2. Agent Action Flow

### Human Approval Mode (default)

```mermaid
sequenceDiagram
    actor Analyst
    participant UI as Chat UI
    participant API as FastAPI
    participant G as LangGraph
    participant LLM as Claude (Bedrock)
    participant MCP as MCP Server

    Analyst->>UI: "Show me failed SSH logins from 185.220.101.33"
    UI->>API: POST /api/v1/chat {message, mode: "human_approval"}

    rect rgb(240, 240, 255)
        Note over G: LangGraph Execution (thread_id: abc-123)
        API->>G: graph.invoke(state, config={thread_id})

        G->>LLM: classify_intent(message)
        LLM-->>G: {intent: "soc_query"}

        G->>LLM: agent(messages + system_prompt)
        LLM-->>G: tool_call: lookup_data_dictionary()
        G->>MCP: call_tool("lookup_data_dictionary")
        MCP-->>G: Table definitions + column types + enum values
        Note over G: Schema is NEVER summarized

        G->>LLM: agent(messages + schema)
        LLM-->>G: tool_call: execute_sql_query(SELECT ...)

        Note over G: 🛑 INTERRUPT — human_approval node
        G->>G: interrupt({sql: "SELECT ..."})
    end

    G-->>API: {status: "waiting_approval", thread_id, generated_sql, steps}
    API-->>UI: ChatResponse
    UI->>Analyst: Display SQL + "Approve & Execute" / "Reject" buttons

    alt Analyst approves
        Analyst->>UI: Click "Approve & Execute"
        UI->>API: POST /api/v1/chat/approve {thread_id, approved: true}

        rect rgb(240, 255, 240)
            Note over G: RESUME — same graph, same thread
            API->>G: graph.invoke(Command(resume={approved: true}), config={thread_id})
            G->>MCP: call_tool("execute_sql_query", {query: SELECT ...})
            MCP-->>G: rows[]
            Note over G: Large results are summarized

            G->>LLM: agent(messages + results)
            Note over LLM: Analyze patterns, anomalies,<br/>generate follow-up queries if needed
            LLM-->>G: Structured security report
            G->>G: extract_result → steps, sql
        end

        G-->>API: {status: "completed", output, steps, rows, row_count}
        API-->>UI: ChatResponse
        UI->>Analyst: Display report + data table + reasoning steps
    else Analyst rejects
        Analyst->>UI: Click "Reject" (with optional reason)
        UI->>API: POST /api/v1/chat/approve {thread_id, approved: false, reason: "..."}

        rect rgb(255, 240, 240)
            Note over G: RESUME → agent replans
            API->>G: graph.invoke(Command(resume={approved: false}), config={thread_id})
            G->>G: Inject ToolMessage (rejection notice) → agent
            G->>LLM: agent(messages + rejection reason)
            LLM-->>G: tool_call: execute_sql_query(NEW SELECT ...)
            Note over G: 🛑 INTERRUPT again (new SQL)
        end

        G-->>API: {status: "waiting_approval", generated_sql: NEW SQL}
        API-->>UI: ChatResponse
        UI->>Analyst: Display new SQL for approval
    end
```

### Auto Mode

```mermaid
sequenceDiagram
    actor Analyst
    participant API as FastAPI
    participant G as LangGraph
    participant LLM as Claude (Bedrock)
    participant MCP as MCP Server

    Analyst->>API: POST /api/v1/chat {message, mode: "auto"}

    rect rgb(240, 255, 240)
        Note over G: Full Auto Execution (no interrupt)
        API->>G: graph.invoke(state)
        G->>LLM: classify_intent → "soc_query"

        loop ReAct Loop
            G->>LLM: agent(messages)
            LLM-->>G: tool_call(s)
            G->>MCP: call_tool(name, args)
            MCP-->>G: result
            G->>G: summarize if oversized
        end

        LLM-->>G: Final analysis report
        G->>G: extract_result
    end

    G-->>API: {status: "completed", intent, output, steps, rows}
    API-->>Analyst: ChatResponse with full report
```

## 3. LangGraph State Machine

```mermaid
stateDiagram-v2
    [*] --> classify_intent

    classify_intent --> respond_non_query: greeting / out_of_scope
    classify_intent --> retrieve_memory: soc_query

    respond_non_query --> [*]

    retrieve_memory --> agent

    agent --> tools: has tool_calls (auto mode or non-SQL tool)
    agent --> human_approval: execute_sql_query + human_approval mode
    agent --> extract_result: no tool_calls (done)

    human_approval --> tools: approved
    human_approval --> agent: rejected (replan)

    tools --> summarize: tool outputs ready
    summarize --> agent: continue ReAct loop

    extract_result --> save_memory
    save_memory --> [*]
```

## 4. Project Structure

```
soc-agentic-platform/
├── docker-compose.yml                # 5-service stack (see §5)
├── data/
│   └── init.sql                      # SOC log schema + simulated attack scenarios
├── trino/
│   └── postgresql.properties         # Trino → PostgreSQL catalog config
│
├── mcp-server/                       # MCP Server — tools only, no LLM logic
│   ├── Dockerfile                    # Python 3.11 — runs FastMCP SSE server
│   ├── pyproject.toml                # fastmcp, sqlalchemy-trino
│   ├── .env                          # TRINO_URI, MCP_SERVER_HOST/PORT
│   └── server/
│       ├── __main__.py               # Entrypoint (python -m server)
│       ├── main.py                   # create_server() — registers MCP tools
│       └── engine.py                 # TrinoEngine — query exec + dynamic schema introspection
│
├── ai-service/                       # AI Service — REST API + LangGraph Agent
│   ├── Dockerfile                    # Python 3.11 — runs FastAPI (python -m src)
│   ├── pyproject.toml                # langgraph, langchain, fastapi, boto3
│   ├── .env                          # AWS/OpenAI credentials, app settings
│   └── src/
│       ├── __main__.py               # FastAPI app + lifespan (uvicorn entrypoint)
│       ├── config.py                 # Dataclass-based config from env vars
│       ├── globals.py                # ServiceContainer DI factory
│       │
│       ├── core/                     # Domain — pure entities & port ABCs
│       │   ├── entities.py           # Intent enum
│       │   └── provider.py           # LLMProvider ABC
│       │
│       ├── providers/                # Adapters — @provider auto-discovery
│       │   ├── loader.py             # @provider decorator + pkgutil walk
│       │   ├── llm/
│       │   │   ├── bedrock.py        # @provider("bedrock_llm") — AWS Bedrock
│       │   │   └── openai.py         # @provider("openai_llm") — OpenAI-compatible
│       │   ├── mcp/
│       │   │   └── registry.py       # MCPRegistry — discovers tools from MCP servers
│       │   └── memory/               # Long-term memory adapter (Graphiti + FalkorDB)
│       │       ├── config.py          # MemoryConfig dataclass
│       │       └── service.py         # MemoryService — retrieve/save via Graphiti
│       │
│       ├── pipelines/                # LangGraph orchestration
│       │   ├── common.py             # ToolRegistry (extensible tool management)
│       │   ├── prompts.py            # All LLM prompt templates
│       │   └── generation/           # NLQ → SQL → Analysis pipeline
│       │       ├── state.py          # SOCGraphState (TypedDict)
│       │       ├── nodes.py          # Graph nodes (human_approval, agent, etc.)
│       │       ├── memory_nodes.py   # retrieve_memory + save_memory graph nodes
│       │       ├── builder.py        # build_graph() → compiled StateGraph
│       │       └── utils/
│       │           └── summarizer.py # Token estimation + content compression
│       │
│       └── web/                      # HTTP layer
│           ├── platform/             # LangGraph Platform API (threads, SSE streaming)
│           │   ├── router.py         # /threads, /info endpoints
│           │   ├── streaming.py      # SSE graph execution
│           │   ├── serializers.py    # Message serialization
│           │   └── thread_store.py   # In-memory thread metadata
│           └── v1/
│               ├── schemas.py        # Pydantic request/response models
│               ├── dependencies.py   # FastAPI DI (get_graph)
│               ├── exceptions.py     # Custom exception handlers
│               ├── routers/
│               │   └── chat.py       # Thin HTTP handlers
│               └── services/
│                   └── chat.py       # Business logic (graph invocation)
│
├── semantic-engine/                   # Semantic Engine — schema indexing + vector search
│   ├── Dockerfile                    # Python 3.11 — FastAPI + FalkorDB client
│   ├── pyproject.toml                # falkordb, sentence-transformers
│   └── src/
│       ├── models.py                 # TableNode, ColumnNode, SchemaGraph dataclasses
│       ├── schema_introspector.py    # Trino introspection → SchemaGraph
│       ├── graph_loader.py           # Load schema into FalkorDB with vector indices
│       ├── finder.py                 # SchemaFinder — KNN + FK expansion
│       ├── embeddings.py             # EmbeddingClient (local or remote)
│       └── web/                      # FastAPI /api/v1/find endpoint
│
└── chat-ui/                          # Chat Chat UI
    ├── Dockerfile                    # Python 3.11 — runs Chat
    ├── requirements.txt              # Chat, requests
    ├── .env                          # API_BASE_URL
    ├── main.py                       # Chat entrypoint
    ├── chat_ui.py                    # Chat rendering + reasoning steps display
    └── components.py                 # Sidebar settings
```

## 5. Quick Start

### Prerequisites

- Docker & Docker Compose
- AWS credentials with Bedrock access (Claude model)

### 1. Configure environment

```bash
# ai-service — fill in AWS credentials
cp ai-service/.env.example ai-service/.env

# mcp-server — defaults usually work
cp mcp-server/.env.example mcp-server/.env

# chat-ui — defaults usually work
cp chat-ui/.env.example chat-ui/.env

# Add trino datasource config, e.g.
./trino/clickhouse_dev.properties

# Add datasource metadata to semantic engine, e.g.
./semantic-engine/metadata/csp_waf.yaml

```

### 2. Start the stack

```bash
docker compose up --build
```

This starts all services:

| Service | Container | URL | Purpose |
|---------|-----------|-----|---------|
| PostgreSQL | soc-postgres | :5432 | SOC log data store |
| Trino | soc-trino | :8080 | Federated query engine |
| FalkorDB | soc-falkordb | :6379 | Graph DB for schema vector index |
| Semantic Engine | soc-semantic-engine | :9100 | Schema indexing + semantic search |
| MCP Server | soc-mcp-server | :9000 | Tool server (data dictionary + SQL execution) |
| AI Service | soc-ai-service | :8000 | REST API + LangGraph agent |
| Chat UI | soc-chat-ui | http://127.0.0.1:3001 | Chat interface for analysts |
| Local Embeddings | soc-local-embeddings | :8900 | Sentence-transformer embedding server |

## 6. API Reference

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/v1/health` | Health check |
| `POST` | `/api/v1/chat` | Send a message to the SOC agent |
| `POST` | `/api/v1/chat/approve` | Approve or reject a pending SQL query |

### Example: Human Approval Flow (Interrupt / Resume)

```bash
# Step 1: Send message — graph pauses at human_approval node
curl -X POST http://127.0.0.1:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -d '{
    "message": "Show me the top 10 IPs with failed logins",
    "execution_mode": "human_approval"
  }'
# Response:
# {
#   "status": "waiting_approval",
#   "thread_id": "a1b2c3d4-...",
#   "intent": "soc_query",
#   "output": "Here is the SQL query...",
#   "generated_sql": "SELECT src_ip, COUNT(*) ...",
#   "steps": [...],
#   "rows": [],
#   "row_count": 0
# }

# Step 2a: Approve — graph resumes, executes SQL, analyzes results
curl -X POST http://127.0.0.1:8000/api/v1/chat/approve \
  -H "Content-Type: application/json" \
  -d '{
    "thread_id": "a1b2c3d4-...",
    "approved": true
  }'
# Response:
# {
#   "status": "completed",
#   "thread_id": "a1b2c3d4-...",
#   "output": "## Summary\n...",
#   "rows": [...],
#   "row_count": 10
# }

# Step 2b: Reject — agent replans with a different SQL
curl -X POST http://127.0.0.1:8000/api/v1/chat/approve \
  -H "Content-Type: application/json" \
  -d '{
    "thread_id": "a1b2c3d4-...",
    "approved": false,
    "reason": "Filter by last 24 hours only"
  }'
# Response:
# {
#   "status": "waiting_approval",
#   "thread_id": "a1b2c3d4-...",
#   "generated_sql": "SELECT src_ip, COUNT(*) ... WHERE event_time > now() - interval '24' hour ...",
#   ...
# }
```

## 7. Extending the Platform

### 7.1 Adding a New MCP Server (New Tools)

MCP servers expose tools to the agent. The agent auto-discovers all tools at startup.

**Step 1: Create the MCP server**

```python
# my-mcp-server/server/main.py
from fastmcp import FastMCP

mcp = FastMCP("threat_intel")

@mcp.tool()
def lookup_ioc(indicator: str) -> str:
    """Look up an indicator of compromise (IP, hash, domain) against threat intel feeds."""
    # your implementation
    return result
```

**Step 2: Add to `docker-compose.yml`**

```yaml
my-mcp-server:
  build: ./my-mcp-server
  container_name: soc-my-mcp-server
  env_file:
    - ./my-mcp-server/.env
  networks:
    - soc-net
```

**Step 3: Register in `ai-service` via `MCP_SERVERS` env var**

In `docker-compose.yml` → `ai-service` → `environment`, add to the JSON array:

```yaml
environment:
  - 'MCP_SERVERS=[
      {"name":"soc_data","url":"http://mcp-server:9000/sse","tool_config":{...}},
      {"name":"threat_intel","url":"http://my-mcp-server:9001/sse","tool_config":{"lookup_ioc":{"summarizable":false}}}
    ]'
```

**`MCP_SERVERS` format:**

```json
[
  {
    "name": "server_name",
    "url": "http://<container-name>:<port>/sse",
    "tool_config": {
      "tool_name": {
        "summarizable": true | false
      }
    }
  }
]
```

| Field | Description |
|-------|-------------|
| `name` | Identifier for the MCP server (used in logs) |
| `url` | SSE endpoint URL — must use docker network hostname |
| `tool_config.<tool>.summarizable` | `true` = output compressed when exceeding token threshold (good for large results); `false` = always passed as-is |

**Step 4: Restart**

```bash
docker compose up --build ai-service my-mcp-server
```

The agent will auto-discover and register tools from the new server.

### 7.2 Adding a New Data Source (Database)

**Step 1: Add a Trino catalog**

Create `trino/<catalog_name>.properties`:

```properties
connector.name=postgresql
connection-url=jdbc:postgresql://my-db-host:5432/mydb
connection-user=user
connection-password=pass
```

Trino supports many connectors: PostgreSQL, MySQL, Hive, Iceberg, Delta Lake, etc. See [Trino connectors](https://trino.io/docs/current/connector.html).

**Step 2: Mount in `docker-compose.yml`**

```yaml
trino:
  volumes:
    - ./trino/postgresql.properties:/etc/trino/catalog/postgresql.properties
    - ./trino/my_catalog.properties:/etc/trino/catalog/my_catalog.properties
```

**Step 3: Point the MCP server to the new catalog**

In `mcp-server/.env`:

```env
TRINO_URI=trino://user@trino:8080/my_catalog/my_schema
```

**Step 4: Semantic engine auto-indexes**

The semantic engine introspects all tables from Trino at startup and builds the FalkorDB graph index. No manual action needed — just restart.

### 7.3 Memory Configuration

Long-term memory (Graphiti + FalkorDB) stores query patterns and database facts across conversations.

| Variable | Default | Where | Description |
|----------|---------|-------|-------------|
| `MEMORY_ENABLED` | `false` | `docker-compose.yml` or `ai-service/.env` | Toggle memory on/off |
| `FALKORDB_HOST` | `falkordb` | same | FalkorDB hostname |
| `FALKORDB_PORT` | `6379` | same | FalkorDB port |
| `MEMORY_GRAPH_NAME` | `soc_memory` | same | Graph name (separate from `soc_schema`) |

When enabled, the agent:
- **Retrieves** similar past queries before generating SQL (learn from success, avoid failures)
- **Saves** each query interaction in background after completion (SQL, success/fail, conversation summary)

### 7.4 LLM Provider Configuration

Set in `ai-service/.env`:

| Provider | `LLM_PROVIDER` | Required vars |
|----------|-----------------|---------------|
| AWS Bedrock | `bedrock_llm` | `AWS_MODEL_ID`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_REGION` |
| OpenAI-compatible | `openai_llm` | `OPENAI_API_BASE`, `OPENAI_API_KEY`, `OPENAI_MODEL_NAME` |

The OpenAI provider works with Ollama, vLLM, LiteLLM, or any OpenAI-API-compatible endpoint.

## 8. Tech Stack

| Component | Technology |
|-----------|-----------|
| Agent orchestrator | LangGraph + LangChain |
| LLM | OpenAI compatible (whatever) |
| Query engine | Trino (federated SQL) |
| Database | PostgreSQL |
| Backend API | FastAPI |
| UI | Langchain template |
| Tool protocol | MCP (Model Context Protocol) |
| Schema search | FalkorDB (graph + custom vector search) |
| Embeddings | Sentence-transformer (whatever) |
| Monitoring | Langfuse |

## 9. Testing

```bash
# Run all tests (requires dependencies from each sub-project)
pytest

# Run tests for a specific service
pytest test/ai_service/
pytest test/semantic_engine/
pytest test/mcp_server/
pytest test/chat_ui/
```

Tests use mocks for external services (Trino, FalkorDB, LLM) and run without infrastructure.
