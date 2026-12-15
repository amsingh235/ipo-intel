"""Small helpers shared across the agent runtime."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(ts: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; treat them as UTC."""
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def get(obj: Any, name: str, default: Any = None) -> Any:
    """Attribute-or-key access (SDK models, SimpleNamespace fakes, and dicts alike)."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def to_plain(obj: Any, _depth: int = 0) -> Any:
    """Convert pydantic models, dataclasses, ORM-ish objects, enums and dates into JSON-safe values.

    NaN/inf become None (a missing number stays missing, never 0)."""
    if _depth > 12:
        return str(obj)
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if hasattr(obj, "model_dump"):
        try:
            return to_plain(obj.model_dump(mode="json"), _depth + 1)
        except Exception:  # noqa: BLE001
            return to_plain(obj.model_dump(), _depth + 1)
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_plain(getattr(obj, f.name), _depth + 1) for f in dataclasses.fields(obj)}
    if isinstance(obj, dict):
        return {str(k): to_plain(v, _depth + 1) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set, frozenset)):
        return [to_plain(v, _depth + 1) for v in obj]
    try:  # numpy scalars
        import numpy as np
        if isinstance(obj, np.generic):
            return to_plain(obj.item(), _depth + 1)
        if isinstance(obj, np.ndarray):
            return to_plain(obj.tolist(), _depth + 1)
    except Exception:  # noqa: BLE001
        pass
    if hasattr(obj, "__table__"):  # SQLAlchemy ORM row
        return {c.name: to_plain(getattr(obj, c.key, None), _depth + 1) for c in obj.__table__.columns}
    if hasattr(obj, "__dict__"):
        return {k: to_plain(v, _depth + 1) for k, v in vars(obj).items() if not k.startswith("_")}
    return str(obj)


def jsonable(obj: Any) -> Any:
    """Round-trip through json so the value is guaranteed storable in a JSON column."""
    return json.loads(json.dumps(to_plain(obj), default=str))


def sha256_json(obj: Any) -> str:
    return hashlib.sha256(json.dumps(to_plain(obj), sort_keys=True, default=str).encode()).hexdigest()


def clamp01(x: Any, default: float = 0.5) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    if math.isnan(v):
        return default
    return min(1.0, max(0.0, v))


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[... truncated: {len(text) - limit} more characters not shown]"
