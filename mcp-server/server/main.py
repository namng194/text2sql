"""MCP server main — creates FastMCP instance and starts SSE transport."""

from __future__ import annotations

import logging
import os

import httpx
from fastmcp import FastMCP
import mcp

from server.engine import TrinoEngine

logger = logging.getLogger(__name__)


def create_server() -> FastMCP:
    """Build the FastMCP server with SOC data tools."""
    trino_uri = os.getenv("TRINO_URI", "trino://soc_user@trino:8080/postgresql/public")
    semantic_engine_url = os.getenv("SEMANTIC_ENGINE_URL", "http://semantic-engine:9100")
    engine = TrinoEngine(trino_uri)

    mcp = FastMCP("SOC_Data_Layer")

    @mcp.tool()
    def find_relevant_schema(question: str) -> str:
        """Search the semantic engine for database tables relevant to a natural-language question.

        Uses vector similarity search over table/column descriptions to find the most
        relevant schema context. Call this BEFORE writing SQL to understand which tables
        and columns are available for the query.

        Parameter is the user's question or a rephrased search query.
        """
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(
                    f"{semantic_engine_url}/api/v1/find",
                    json={"question": question, "top_k": 3},
                )
                resp.raise_for_status()
                data = resp.json()
                return data.get("formatted_schema", "No schema found.")
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 503:
                return "Schema not yet indexed. Please index the schema first via the UI."
            return f"Semantic engine error: {e.response.status_code}"
        except Exception as e:
            logger.warning("Semantic engine proxy failed: %s", e)
            return f"Semantic engine unavailable: {e}"

    @mcp.tool()
    def lookup_data_dictionary() -> str:
        """Look up the full data dictionary to understand ALL SOC log table structures.

        Returns the complete schema of all tables. Use find_relevant_schema first for
        targeted search; only call this if you need the full picture.
        """
        return engine.get_schema()


    @mcp.tool()
    def parse_trino_sql(query: str) -> str:
        """Parse and validate a SQL query for Trino dialect. Returns formatted SQL or an error message.

        Fixes common LLM-generated SQL mistakes:
        - Removes trailing semicolons (Trino rejects them)
        - Validates only DML statements are used (SELECT/INSERT/UPDATE/DELETE)
        - Uppercases keywords for readability

        Call this AFTER receiving schema (from find_relevant_schema or lookup_data_dictionary)
        and BEFORE execute_sql_query to catch syntax issues early.
        """
        from server.engine import TrinoSQLParser
        try:
            formatted_sql = TrinoSQLParser.parse(query)
            return formatted_sql
        except ValueError as e:
            return f"SQL validation error: {e}"
        except Exception as e:
            return f"SQL parse error: {e}"

    @mcp.tool()
    def execute_sql_query(query: str) -> str:
        """Execute a SQL query (Trino dialect) against the SOC database. Parameter is the SQL query string."""
        result = engine.execute(query)
        if result.error:
            return f"Query error: {result.error}"
        return str(result.rows)

    @mcp.tool()
    def describe_table(table_name: str) -> str:
        """Get the exact column names and data types for a specific table.

        Returns each column's name, data type, and nullability. Use this to verify
        column types BEFORE writing SQL — especially to know which columns are VARBINARY
        (need FROM_UTF8) vs TIMESTAMP/INTEGER (use directly).

        Parameter is the fully-qualified table name.
        """
        result = engine.execute(f"DESCRIBE {table_name}")
        if result.error:
            return f"Describe error: {result.error}"
        if not result.rows:
            return f"No columns found for table '{table_name}'."

        lines = []
        for row in result.rows:
            vals = list(row.values())

            col_name = vals[0] if len(vals) > 0 else "?"
            col_type = vals[1] if len(vals) > 1 else "?"
            extra = vals[2] if len(vals) > 2 else ""

            line = f"  {col_name}: {col_type}"
            if extra:
                line += f" ({extra})"
            lines.append(line)

        return f"Table '{table_name}':\n" + "\n".join(lines)

    return mcp


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    )

    host = os.getenv("MCP_SERVER_HOST", "0.0.0.0")
    port = int(os.getenv("MCP_SERVER_PORT", "9000"))

    server = create_server()
    logger.info("Starting MCP server on %s:%d", host, port)
    server.run(transport="sse", host=host, port=port)
