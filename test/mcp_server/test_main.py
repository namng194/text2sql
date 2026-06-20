"""Unit tests for mcp-server create_server."""

from __future__ import annotations

from unittest.mock import MagicMock, patch


class TestCreateServer:
    @patch("server.main.TrinoEngine")
    @patch.dict("os.environ", {"TRINO_URI": "trino://test@host:8080/catalog/schema"})
    def test_creates_server_with_tools(self, mock_engine_class):
        mock_engine_class.return_value = MagicMock()
        from server.main import create_server

        server = create_server()
        assert server is not None
        assert server.name == "SOC_Data_Layer"
