"""Unit tests for ai-service graph builder."""

from __future__ import annotations

from unittest.mock import MagicMock

from langchain_core.messages import AIMessage

from src.pipelines.generation.builder import build_graph


class TestBuildGraph:
    def _make_mock_llm(self):
        llm = MagicMock()
        llm.bind_tools.return_value = llm
        llm.invoke.return_value = AIMessage(content="mocked")
        return llm

    def _make_mock_registry(self):
        registry = MagicMock()
        registry.get_all_tools.return_value = []
        return registry

    def test_graph_compiles_successfully(self):
        llm = self._make_mock_llm()
        registry = self._make_mock_registry()
        graph = build_graph(llm, registry)
        assert graph is not None

    def test_graph_has_expected_nodes(self):
        llm = self._make_mock_llm()
        registry = self._make_mock_registry()
        graph = build_graph(llm, registry)
        node_names = set(graph.get_graph().nodes.keys())
        expected = {"classify_intent", "respond_non_query", "retrieve_memory", "agent", "tools", "summarize", "human_approval", "extract_result", "save_memory"}
        assert expected.issubset(node_names)
