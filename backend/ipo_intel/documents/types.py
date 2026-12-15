"""Small result types of the documents service."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SectionSpan(BaseModel):
    key: str
    title: str
    page_start: int          # 1-based, inclusive
    page_end: int            # 1-based, inclusive
    confidence: float = Field(ge=0, le=1)
    signals: list[str] = Field(default_factory=list)   # which evidence supported the span (heading, toc, ...)


class PageHit(BaseModel):
    page_no: int
    score: float
    snippet: str


class QuoteCheck(BaseModel):
    found: bool
    page_no: int | None
    score: float = Field(ge=0, le=1)
    method: Literal["exact", "normalized", "fuzzy"] | None = None
