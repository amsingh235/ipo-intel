"""FastAPI app: ``uvicorn ipo_intel.api.main:app --port 8000`` (run from backend/)."""
from __future__ import annotations

import asyncio
import importlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ..config import settings
from .deps import get_db_url
from .routers import dashboard, documents, history, ipos, models, reports, runs, system

log = logging.getLogger(__name__)


def _recover() -> None:
    try:
        fn = importlib.import_module("ipo_intel.agents.runtime").recover_stalled
        n = fn(get_db_url())
        log.info("recover_stalled: %s task(s) marked stalled", n)
    except Exception as e:  # agents module may be absent or DB down; the API must still start
        log.warning("recover_stalled skipped: %s: %s", type(e).__name__, e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await asyncio.to_thread(_recover)
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="IPO Intelligence API", version="0.1.0", lifespan=lifespan,
                  description="Research and education only. No trade execution. See docs/API_CONTRACT.md.")
    origins = [o.strip() for o in settings().cors_origins.split(",") if o.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"],
                       expose_headers=["Last-Event-ID"])
    for mod in (system, dashboard, ipos, documents, runs, reports, models, history):
        app.include_router(mod.router)
    return app


app = create_app()
