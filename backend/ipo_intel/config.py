"""Runtime configuration. Everything comes from environment variables (or backend/.env);
no secret is ever hard-coded. The Claude client resolves credentials itself
(ANTHROPIC_API_KEY, or a profile from `ant auth login`)."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IPO_", env_file=ROOT / "backend" / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://ipo:ipo@localhost:5432/ipo_intel"
    data_dir: Path = ROOT / "data"
    documents_dir: Path = ROOT / "data" / "documents"     # object storage (local); S3/R2 in deployment
    artifacts_dir: Path = ROOT / "data" / "models"        # trained model artefacts + model cards

    # Model routing (Blueprint §7.4). Change here, never inline in agent code.
    model_orchestrator: str = "claude-opus-5-5"
    model_analyst: str = "claude-sonnet-5-5"
    model_extractor: str = "claude-haiku-5-5"
    effort_orchestrator: str = "high"
    effort_analyst: str = "medium"
    effort_extractor: str = "low"

    run_budget_usd: float = 10.0          # hard cap per research run
    monthly_budget_usd: float = 100.0     # soft cap, surfaced in Settings
    enable_web_research: bool = True      # Claude server-side web_search/web_fetch for news/industry/upcoming IPOs
    task_stall_seconds: int = 90          # no heartbeat for this long -> task marked 'stalled'
    external_stall_seconds: int = 900     # external Claude Code workers think between CLI calls; longer window

    cors_origins: str = "http://localhost:3000"


@lru_cache
def settings() -> Settings:
    return Settings()
