"""Historical statistics."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import queries
from ..deps import get_db
from ..schemas import HistoryRow

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("/stats", response_model=list[HistoryRow])
def stats(group_by: Literal["year", "sector", "size_bucket", "ofs_bucket", "subscription_bucket"] = "year",
          db: Session = Depends(get_db)) -> list[dict]:
    return queries.history_stats(db, group_by)
