"""Model performance (delegates to ipo_intel.ml.service)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from ..deps import lazy, to_jsonable

router = APIRouter(prefix="/api/models", tags=["models"])


@router.get("/performance")
def performance() -> Any:
    svc = lazy("ipo_intel.ml.service", "PredictionService")
    try:
        return to_jsonable(svc().performance())
    except Exception as e:
        from fastapi import HTTPException
        raise HTTPException(503, f"ipo_intel.ml.service not available: {type(e).__name__}: {e}") from e
