"""Shared dependencies: DB session, lazy imports of sibling modules, runtime-settings file."""
from __future__ import annotations

import importlib
import json
import logging
import math
import os
import tempfile
from collections.abc import Iterator
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import settings
from ..db.session import SessionLocal

log = logging.getLogger(__name__)

SECRET_HINTS = ("key", "token", "secret", "password", "passwd", "credential", "auth", "bearer", "apikey")
OVERRIDABLE = {"run_budget_usd", "monthly_budget_usd", "web_research_enabled"}


def get_db_url() -> str:
    """Database URL. Overridable in tests via ``app.dependency_overrides`` or IPO_DATABASE_URL."""
    return os.environ.get("IPO_DATABASE_URL") or settings().database_url


def get_db(db_url: str = Depends(get_db_url)) -> Iterator[Session]:
    s = SessionLocal(db_url)()
    try:
        yield s
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def lazy(module: str, attr: str | None = None) -> Any:
    """Import a sibling module (or attribute) at request time; 503 with a clear reason if absent."""
    try:
        mod = importlib.import_module(module)
        return getattr(mod, attr) if attr else mod
    except Exception as e:  # ImportError, AttributeError, or anything raised at import time
        raise HTTPException(status_code=503, detail=f"{module} not available: {type(e).__name__}: {e}") from e


def lazy_first(candidates: list[tuple[str, str]]) -> Any:
    """Try several (module, attr) locations; 503 naming all of them when none works."""
    errs = []
    for module, attr in candidates:
        try:
            return getattr(importlib.import_module(module), attr)
        except Exception as e:
            errs.append(f"{module}.{attr}: {type(e).__name__}: {e}")
    raise HTTPException(status_code=503, detail="analytics not available: " + "; ".join(errs))


def num(x: Any) -> float | None:
    """Float or None (NaN/inf become None, never 0)."""
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if (math.isnan(v) or math.isinf(v)) else v


def to_jsonable(obj: Any) -> Any:
    """Pydantic / dataclass / dict / list -> plain JSON-able structure; NaN -> None."""
    if obj is None or isinstance(obj, (str, bool, int)):
        return obj
    if isinstance(obj, float):
        return num(obj)
    if isinstance(obj, BaseModel):
        return to_jsonable(obj.model_dump(mode="python"))
    if is_dataclass(obj) and not isinstance(obj, type):
        return to_jsonable(asdict(obj))
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_jsonable(v) for v in obj]
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if hasattr(obj, "item"):  # numpy scalar
        try:
            return to_jsonable(obj.item())
        except Exception:
            pass
    return str(obj)


def build(cls: Any, **kwargs: Any) -> Any:
    """Instantiate a sibling-module class from the kwargs it actually declares (pydantic or dataclass)."""
    fields = getattr(cls, "model_fields", None)
    if fields is None:
        fields = getattr(cls, "__dataclass_fields__", None)
    if fields is None:
        import inspect
        params = inspect.signature(cls).parameters
        if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
            return cls(**kwargs)
        fields = params
    return cls(**{k: v for k, v in kwargs.items() if k in fields})


# --------------------------------------------------------------------------- runtime overrides
def runtime_settings_path() -> Path:
    return settings().data_dir / "runtime_settings.json"


def load_overrides() -> dict[str, Any]:
    p = runtime_settings_path()
    try:
        raw = json.loads(p.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.warning("runtime_settings.json unreadable: %s", e)
        return {}
    return {k: v for k, v in raw.items() if k in OVERRIDABLE} if isinstance(raw, dict) else {}


def save_overrides(data: dict[str, Any]) -> None:
    p = runtime_settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".rs_", suffix=".json")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump({k: v for k, v in data.items() if k in OVERRIDABLE}, fh, indent=2)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def effective(name: str) -> Any:
    ov = load_overrides()
    return ov[name] if name in ov else getattr(settings(), {"web_research_enabled": "enable_web_research"}.get(name, name))


def llm_configured() -> bool:
    try:
        fn = importlib.import_module("ipo_intel.agents.runtime").llm_configured
        return bool(fn())
    except Exception:
        return False
