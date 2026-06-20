"""Unit tests for ai-service chat service helper functions."""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage

from src.web.v1.services.chat import _build_messages, _extract_rows, _safe_parse_list


class TestBuildMessages:
    def test_basic_conversation(self):
        history = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi there"},
        ]
        msgs = _build_messages(history, "show alerts")
        assert len(msgs) == 3
        assert isinstance(msgs[0], HumanMessage)
        assert isinstance(msgs[1], AIMessage)
        assert isinstance(msgs[2], HumanMessage)
        assert msgs[2].content == "show alerts"

    def test_empty_history(self):
        msgs = _build_messages([], "show alerts")
        assert len(msgs) == 1
        assert msgs[0].content == "show alerts"

    def test_truncates_to_last_8(self):
        history = [{"role": "user", "content": f"msg {i}"} for i in range(20)]
        msgs = _build_messages(history, "current")
        # 8 from history + 1 current = 9
        assert len(msgs) == 9

    def test_skips_unknown_roles(self):
        history = [{"role": "system", "content": "ignored"}]
        msgs = _build_messages(history, "hello")
        assert len(msgs) == 1


class TestExtractRows:
    def test_extracts_from_execute_sql_query(self):
        steps = [
            {"tool_name": "lookup_data_dictionary", "tool_output": "schema text"},
            {"tool_name": "execute_sql_query", "tool_output": "[{'alert_id': 1, 'severity': 'high'}]"},
        ]
        rows = _extract_rows(steps)
        assert len(rows) == 1
        assert rows[0]["alert_id"] == 1

    def test_empty_steps(self):
        assert _extract_rows([]) == []

    def test_no_execute_sql_step(self):
        steps = [{"tool_name": "lookup_data_dictionary", "tool_output": "schema"}]
        assert _extract_rows(steps) == []

    def test_invalid_output(self):
        steps = [{"tool_name": "execute_sql_query", "tool_output": "not a list"}]
        assert _extract_rows(steps) == []


class TestSafeParseList:
    def test_valid_list(self):
        result = _safe_parse_list("[{'a': 1}, {'a': 2}]")
        assert result == [{"a": 1}, {"a": 2}]

    def test_empty_string(self):
        assert _safe_parse_list("") is None

    def test_empty_list(self):
        assert _safe_parse_list("[]") is None

    def test_invalid_syntax(self):
        assert _safe_parse_list("not python") is None

    def test_non_list(self):
        assert _safe_parse_list("{'a': 1}") is None
