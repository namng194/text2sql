"""Pydantic request/response models for the semantic engine API."""

from __future__ import annotations

from pydantic import BaseModel, Field


class FindRequest(BaseModel):
    question: str = Field(..., description="Natural language question to find relevant schema for")
    top_k: int = Field(default=3, ge=1, le=10, description="Number of top tables to retrieve")


class ColumnInfo(BaseModel):
    name: str
    data_type: str
    enum_values: list[str] = []


class TableInfo(BaseModel):
    name: str
    description: str
    relevance_score: float
    columns: list[ColumnInfo]
    foreign_keys: list[str] = []


class FindResponse(BaseModel):
    tables: list[TableInfo]
    formatted_schema: str
    total_tables_indexed: int


class HealthResponse(BaseModel):
    status: str
    indexed: bool
    tables_indexed: int
    columns_indexed: int


class RefreshResponse(BaseModel):
    success: bool
    tables_indexed: int
    columns_indexed: int
    message: str
