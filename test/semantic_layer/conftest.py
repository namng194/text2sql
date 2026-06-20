"""Path setup and fixtures for semantic-engine tests."""
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "semantic-engine"))

for _mod in [k for k in sys.modules if k == "src" or k.startswith("src.")]:
    del sys.modules[_mod]

import pytest

from src.models import ColumnNode, ForeignKey, SchemaGraph, TableNode


@pytest.fixture
def sample_schema_graph() -> SchemaGraph:
    """Pre-built SchemaGraph with 3 tables and FK relationships."""
    graph = SchemaGraph()

    auth_logs = TableNode(
        name="auth_logs",
        description="auth_logs: authentication events",
        columns=[
            ColumnNode(name="event_id", data_type="INTEGER", description="event_id (INTEGER)", table_name="auth_logs"),
            ColumnNode(name="user_id", data_type="INTEGER", description="user_id (INTEGER)", table_name="auth_logs"),
            ColumnNode(
                name="status",
                data_type="VARCHAR",
                description="status (VARCHAR) — possible values: SUCCESS, FAILED",
                table_name="auth_logs",
                enum_values=["SUCCESS", "FAILED"],
            ),
            ColumnNode(name="src_ip", data_type="VARCHAR", description="src_ip (VARCHAR)", table_name="auth_logs"),
        ],
        foreign_keys=[ForeignKey(column="user_id", references_table="users", references_column="user_id")],
    )

    users = TableNode(
        name="users",
        description="users: user directory with roles",
        columns=[
            ColumnNode(name="user_id", data_type="INTEGER", description="user_id (INTEGER)", table_name="users"),
            ColumnNode(name="username", data_type="VARCHAR", description="username (VARCHAR)", table_name="users"),
            ColumnNode(
                name="role",
                data_type="VARCHAR",
                description="role (VARCHAR) — possible values: admin, analyst",
                table_name="users",
                enum_values=["admin", "analyst"],
            ),
        ],
    )

    alerts = TableNode(
        name="alerts",
        description="alerts: SIEM alerts with severity",
        columns=[
            ColumnNode(name="alert_id", data_type="INTEGER", description="alert_id (INTEGER)", table_name="alerts"),
            ColumnNode(
                name="severity",
                data_type="VARCHAR",
                description="severity (VARCHAR) — possible values: low, medium, high, critical",
                table_name="alerts",
                enum_values=["low", "medium", "high", "critical"],
            ),
            ColumnNode(name="user_name", data_type="VARCHAR", description="user_name (VARCHAR)", table_name="alerts"),
        ],
        foreign_keys=[ForeignKey(column="user_name", references_table="users", references_column="username")],
    )

    graph.add_table(auth_logs)
    graph.add_table(users)
    graph.add_table(alerts)

    return graph
