"""System: health, settings, sources."""
from __future__ import annotations

import math
from collections import Counter
from importlib import metadata
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ...config import settings
from ...contracts import DISCLAIMER
from ...db import models as m
from .. import queries
from ..deps import OVERRIDABLE, SECRET_HINTS, effective, get_db, llm_configured, load_overrides, save_overrides
from ..schemas import HealthOut, ModelNames, SettingsOut, SourceOut

router = APIRouter(prefix="/api", tags=["system"])


def _version() -> str:
    try:
        return metadata.version("ipo_intel")
    except Exception:
        return "0.1.0"


def _models() -> ModelNames:
    s = settings()
    return ModelNames(orchestrator=s.model_orchestrator, analyst=s.model_analyst, extractor=s.model_extractor)


@router.get("/health", response_model=HealthOut)
def health(db: Session = Depends(get_db)) -> HealthOut:
    try:
        db.execute(text("SELECT 1"))
        ok = True
    except Exception:
        ok = False
    return HealthOut(status="ok" if ok else "degraded", db=ok, llm_configured=llm_configured(),
                     web_research_enabled=bool(effective("web_research_enabled")), models=_models(),
                     version=_version(), disclaimer=DISCLAIMER)


def _settings_out(db: Session) -> SettingsOut:
    s = settings()
    return SettingsOut(models=_models(),
                       efforts=ModelNames(orchestrator=s.effort_orchestrator, analyst=s.effort_analyst,
                                          extractor=s.effort_extractor),
                       run_budget_usd=float(effective("run_budget_usd")),
                       monthly_budget_usd=float(effective("monthly_budget_usd")),
                       month_to_date_cost_usd=queries.month_to_date_cost(db), llm_configured=llm_configured(),
                       web_research_enabled=bool(effective("web_research_enabled")))


@router.get("/settings", response_model=SettingsOut)
def get_settings(db: Session = Depends(get_db)) -> SettingsOut:
    return _settings_out(db)


@router.put("/settings", response_model=SettingsOut)
async def put_settings(request: Request, db: Session = Depends(get_db)) -> SettingsOut:
    """Persist non-secret overrides only. Unknown keys are rejected; secret-looking keys get an explicit refusal."""
    try:
        body: Any = await request.json()
    except Exception:
        raise HTTPException(400, "body must be a JSON object")
    if not isinstance(body, dict) or not body:
        raise HTTPException(400, "body must be a non-empty JSON object")
    secretish = [k for k in body if any(h in str(k).lower() for h in SECRET_HINTS)]
    if secretish:
        raise HTTPException(400, f"refused: secrets are never accepted over the API (keys: {sorted(map(str, secretish))}). "
                                 "Set ANTHROPIC_API_KEY in the server environment.")
    unknown = [k for k in body if k not in OVERRIDABLE]
    if unknown:
        raise HTTPException(422, f"unknown settings: {sorted(map(str, unknown))}; allowed: {sorted(OVERRIDABLE)}")
    clean: dict[str, Any] = {}
    for k, v in body.items():
        if k == "web_research_enabled":
            if not isinstance(v, bool):
                raise HTTPException(422, "web_research_enabled must be a boolean")
        else:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
                raise HTTPException(422, f"{k} must be a positive number")
            v = float(v)
        clean[k] = v
    save_overrides({**load_overrides(), **clean})
    return _settings_out(db)


@router.get("/sources", response_model=list[SourceOut])
def sources(db: Session = Depends(get_db)) -> list[SourceOut]:
    counts: Counter[str] = Counter()
    for model in (m.IPO, m.SubscriptionSnapshot, m.ListingOutcome, m.GMPObservation, m.AnchorAllocation,
                  m.Document, m.FinancialLine, m.PeerMapping):
        for sid, n in db.execute(select(model.source_id, func.count()).where(model.source_id.isnot(None))
                                 .group_by(model.source_id)):
            counts[sid] += n
    rows = db.execute(select(m.Source).order_by(m.Source.source_id)).scalars().all()
    return [SourceOut(source_id=r.source_id, name=r.name, publisher=r.publisher, url=r.url, data_class=r.data_class,
                      reliability=r.reliability, license=r.license, retrieved_at=r.retrieved_at,
                      published_at=r.published_at, notes=r.notes, record_count=counts.get(r.source_id, 0))
            for r in rows]
