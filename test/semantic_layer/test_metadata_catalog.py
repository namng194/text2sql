"""Tests for MetadataCatalog and TrinoLoader metadata integration."""

import os
import tempfile
from pathlib import Path

import pytest

from src.loaders.metadata_catalog import MetadataCatalog
from src.loaders.trino_loader import TrinoLoader


# ── MetadataCatalog unit tests ──────────────────────────────────────────────


class TestMetadataCatalog:
    def _write_yaml(self, tmpdir: Path, filename: str, content: str) -> None:
        (tmpdir / filename).write_text(content, encoding="utf-8")

    def test_load_single_file(self, tmp_path):
        self._write_yaml(tmp_path, "test.yaml", """
tables:
  users:
    description: "User directory"
    columns:
      id:
        description: "Primary key"
      name:
        description: "Full name"
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        assert catalog.has_table("users")
        assert catalog.get_table_description("users") == "User directory"
        assert catalog.get_column_description("users", "id") == "Primary key"

    def test_load_multiple_files_merged(self, tmp_path):
        self._write_yaml(tmp_path, "a.yaml", """
tables:
  table_a:
    description: "Table A"
    columns: {}
""")
        self._write_yaml(tmp_path, "b.yaml", """
tables:
  table_b:
    description: "Table B"
    columns: {}
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        assert catalog.has_table("table_a")
        assert catalog.has_table("table_b")

    def test_table_notes_included_in_description(self, tmp_path):
        self._write_yaml(tmp_path, "test.yaml", """
tables:
  logs:
    description: "Access logs"
    notes:
      - "Cast status as integer"
    columns: {}
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        desc = catalog.get_table_description("logs")
        assert "Access logs" in desc
        assert "Cast status as integer" in desc

    def test_column_notes_included(self, tmp_path):
        self._write_yaml(tmp_path, "test.yaml", """
tables:
  logs:
    description: "Logs"
    columns:
      status:
        description: "HTTP status code"
        notes: "Cast with toUInt16"
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        desc = catalog.get_column_description("logs", "status")
        assert "HTTP status code" in desc
        assert "toUInt16" in desc

    def test_relationships_loaded(self, tmp_path):
        self._write_yaml(tmp_path, "test.yaml", """
tables: {}
relationships:
  - from_table: error_log
    from_column: request_id
    to_table: access_log
    to_column: request_id
    description: "Correlate WAF events"
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        rels = catalog.get_relationships()
        assert len(rels) == 1
        assert rels[0]["from_table"] == "error_log"
        assert rels[0]["to_table"] == "access_log"

    def test_nonexistent_table_returns_none(self):
        catalog = MetadataCatalog()
        catalog.load()
        assert catalog.get_table_description("nope") is None
        assert catalog.get_column_description("nope", "col") is None

    def test_no_dir_does_not_crash(self):
        catalog = MetadataCatalog(None)
        catalog.load()  # should not raise
        assert catalog.table_names == []

    def test_invalid_yaml_skipped(self, tmp_path):
        (tmp_path / "bad.yaml").write_text("{{invalid yaml", encoding="utf-8")
        self._write_yaml(tmp_path, "good.yaml", """
tables:
  valid:
    description: "Valid table"
    columns: {}
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        assert catalog.has_table("valid")

    def test_string_column_shorthand(self, tmp_path):
        self._write_yaml(tmp_path, "test.yaml", """
tables:
  t:
    description: "Test"
    columns:
      col1: "Just a string description"
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        assert catalog.get_column_description("t", "col1") == "Just a string description"

    def test_column_info_dict(self, tmp_path):
        self._write_yaml(tmp_path, "test.yaml", """
tables:
  t:
    description: "Test"
    columns:
      col1:
        description: "Rich column"
        notes: "Some hint"
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        info = catalog.get_column_info("t", "col1")
        assert info["description"] == "Rich column"

    def test_table_notes_as_string(self, tmp_path):
        self._write_yaml(tmp_path, "test.yaml", """
tables:
  t:
    description: "Test"
    notes: "Single note as string"
    columns: {}
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        notes = catalog.get_table_notes("t")
        assert notes == ["Single note as string"]

    def test_exclude_flag(self, tmp_path):
        self._write_yaml(tmp_path, "test.yaml", """
tables:
  source_table:
    description: "Source"
    columns: {}
  agg_table:
    exclude: true
    description: "Aggregate"
    columns: {}
  another_excluded:
    exclude: true
    description: "Also excluded"
""")
        catalog = MetadataCatalog(tmp_path)
        catalog.load()
        assert not catalog.is_excluded("source_table")
        assert catalog.is_excluded("agg_table")
        assert catalog.is_excluded("another_excluded")
        # Unknown tables are also excluded when catalog has entries
        assert catalog.is_excluded("nonexistent")
        assert set(catalog.excluded_tables) == {"agg_table", "another_excluded"}
        assert catalog.included_tables == ["source_table"]


# ── TrinoLoader + metadata integration tests ────────────────────────────────


class TestTrinoLoaderWithCatalog:
    def test_column_description_includes_metadata(self):
        desc = TrinoLoader._build_column_description(
            "status", "VARCHAR", True, ["200", "403"],
            catalog_desc="HTTP response status code"
        )
        assert "HTTP response status code" in desc
        assert "status (VARCHAR)" in desc
        assert "sample: 200, 403" in desc

    def test_column_description_without_metadata(self):
        desc = TrinoLoader._build_column_description(
            "status", "VARCHAR", True, ["200"],
            catalog_desc=None,
        )
        assert desc.startswith("status (VARCHAR)")

    def test_table_description_includes_metadata(self):
        columns = {
            "id": {"type": "INTEGER", "sample_values": [], "key": "NONE"},
        }
        desc = TrinoLoader._build_table_description(
            "users", columns, [],
            catalog_desc="User directory table for authentication"
        )
        assert "User directory table" in desc
        assert "Table users" in desc


# ── WAF YAML file validation ────────────────────────────────────────────────


class TestWafYamlLoads:
    """Verify the actual csp_waf.yaml file loads correctly."""

    @pytest.fixture
    def waf_catalog(self):
        yaml_dir = Path(__file__).resolve().parents[2] / "semantic-engine" / "metadata"
        catalog = MetadataCatalog(yaml_dir)
        catalog.load()
        return catalog

    def test_access_log_table_exists(self, waf_catalog):
        assert waf_catalog.has_table("csp_waf_access_log_v2")

    def test_error_log_table_exists(self, waf_catalog):
        assert waf_catalog.has_table("csp_waf_error_log")

    def test_access_log_description(self, waf_catalog):
        desc = waf_catalog.get_table_description("csp_waf_access_log_v2")
        assert "HTTP request" in desc
        assert "WAF" in desc

    def test_access_log_columns(self, waf_catalog):
        desc = waf_catalog.get_column_description("csp_waf_access_log_v2", "status")
        assert "HTTP response status code" in desc

    def test_error_log_cscore(self, waf_catalog):
        desc = waf_catalog.get_column_description("csp_waf_error_log", "cscore0")
        assert "NAXSI" in desc or "$SQL" in desc

    def test_virtual_fk_loaded(self, waf_catalog):
        rels = waf_catalog.get_relationships()
        assert len(rels) >= 1
        fk = rels[0]
        assert fk["from_table"] == "csp_waf_error_log"
        assert fk["to_table"] == "csp_waf_access_log_v2"
        assert fk["from_column"] == "request_id"

    def test_casting_notes_in_status(self, waf_catalog):
        desc = waf_catalog.get_column_description("csp_waf_access_log_v2", "status")
        assert "CAST" in desc or "Cast" in desc or "status code" in desc

    def test_source_tables_not_excluded(self, waf_catalog):
        assert not waf_catalog.is_excluded("csp_waf_access_log_v2")
        assert not waf_catalog.is_excluded("csp_waf_error_log")

    def test_derived_tables_excluded(self, waf_catalog):
        excluded = waf_catalog.excluded_tables
        assert "csp_waf_access_request_v2_distributed" in excluded
        assert "csp_waf_block_ips" in excluded
        assert "csp_waf_error_requests" in excluded
        assert "csp_waf_requests" in excluded
        # Should be 21 derived tables (all except source tables)
        assert len(excluded) == 21
