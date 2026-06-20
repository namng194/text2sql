"""Unit tests for ai-service pipeline node functions."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from src.pipelines.generation.nodes import (
    extract_result,
    respond_non_query,
    route_after_approval,
    route_by_intent,
    should_continue,
)


class TestRouteByIntent:
    def test_soc_query_routes_to_agent(self):
        state = {"messages": [], "intent": "soc_query", "execution_mode": "auto"}
        assert route_by_intent(state) == "retrieve_memory"

    def test_greeting_routes_to_respond_non_query(self):
        state = {"messages": [], "intent": "greeting", "execution_mode": "auto"}
        assert route_by_intent(state) == "respond_non_query"

    def test_out_of_scope_routes_to_respond_non_query(self):
        state = {"messages": [], "intent": "out_of_scope", "execution_mode": "auto"}
        assert route_by_intent(state) == "respond_non_query"

    def test_empty_intent_routes_to_respond_non_query(self):
        state = {"messages": [], "intent": "", "execution_mode": "auto"}
        assert route_by_intent(state) == "respond_non_query"


class TestShouldContinue:
    def test_with_tool_calls_auto_mode(self):
        msg = AIMessage(content="", tool_calls=[{"name": "execute_sql_query", "args": {"query": "SELECT 1"}, "id": "1"}])
        state = {"messages": [msg], "intent": "soc_query", "execution_mode": "auto"}
        assert should_continue(state) == "tools"

    def test_with_execute_sql_human_approval_mode(self):
        msg = AIMessage(content="", tool_calls=[{"name": "execute_sql_query", "args": {"query": "SELECT 1"}, "id": "1"}])
        state = {"messages": [msg], "intent": "soc_query", "execution_mode": "human_approval"}
        assert should_continue(state) == "human_approval"

    def test_with_other_tool_human_approval_mode(self):
        msg = AIMessage(content="", tool_calls=[{"name": "lookup_data_dictionary", "args": {}, "id": "1"}])
        state = {"messages": [msg], "intent": "soc_query", "execution_mode": "human_approval"}
        assert should_continue(state) == "tools"

    def test_no_tool_calls(self):
        msg = AIMessage(content="Here is your answer.")
        state = {"messages": [msg], "intent": "soc_query", "execution_mode": "auto"}
        assert should_continue(state) == "extract_result"


class TestRouteAfterApproval:
    def test_approved_routes_to_tools(self):
        msg = AIMessage(content="", tool_calls=[{"name": "execute_sql_query", "args": {"query": "SELECT 1"}, "id": "1"}])
        state = {"messages": [msg], "intent": "soc_query", "execution_mode": "human_approval"}
        assert route_after_approval(state) == "tools"

    def test_rejected_routes_to_agent(self):
        msg = ToolMessage(content="SQL query was REJECTED", tool_call_id="1", name="execute_sql_query")
        state = {"messages": [msg], "intent": "soc_query", "execution_mode": "human_approval"}
        assert route_after_approval(state) == "agent"


class TestRespondNonQuery:
    def test_greeting_response(self):
        state = {"messages": [HumanMessage(content="hello")], "intent": "greeting", "execution_mode": "auto"}
        result = respond_non_query(state)
        assert "messages" in result
        assert len(result["messages"]) == 1
        assert isinstance(result["messages"][0], AIMessage)
        assert result["messages"][0].content != ""

    def test_out_of_scope_response(self):
        state = {"messages": [HumanMessage(content="what is the weather?")], "intent": "out_of_scope", "execution_mode": "auto"}
        result = respond_non_query(state)
        assert isinstance(result["messages"][0], AIMessage)


class TestExtractResult:
    def test_extracts_tool_steps(self):
        messages = [
            HumanMessage(content="show alerts"),
            AIMessage(content="", tool_calls=[{"name": "execute_sql_query", "args": {"query": "SELECT * FROM alerts"}, "id": "tc1"}]),
            ToolMessage(content="[{'alert_id': 1}]", tool_call_id="tc1", name="execute_sql_query"),
            AIMessage(content="Here are the results."),
        ]
        state = {"messages": messages, "intent": "soc_query", "execution_mode": "auto", "generated_sql": None, "steps": []}
        result = extract_result(state)
        assert len(result["steps"]) == 1
        assert result["steps"][0]["tool_name"] == "execute_sql_query"
        assert result["generated_sql"] == "SELECT * FROM alerts"

    def test_no_tool_calls(self):
        messages = [HumanMessage(content="hi"), AIMessage(content="Hello!")]
        state = {"messages": messages, "intent": "greeting", "execution_mode": "auto", "generated_sql": None, "steps": []}
        result = extract_result(state)
        assert result["steps"] == []
        assert result["generated_sql"] is None
