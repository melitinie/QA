"""Pydantic-схемы API."""
from __future__ import annotations

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=10)


class SourceInfo(BaseModel):
    url: str
    title: str | None = None
    distance: float


class ChatResponse(BaseModel):
    question: str
    answer: str
    sources: list[SourceInfo]
    no_context: bool
    route: str = "rag"
    reason: str = ""
    sql: str | None = None
    sql_rows: list[dict] = Field(default_factory=list)
    sql_error: str | None = None


class HealthResponse(BaseModel):
    status: str
    chunks_in_db: int
    embedding_model: str
    llm_model: str


class IngestResponse(BaseModel):
    inserted: int
    parsed: int
    total_in_db: int