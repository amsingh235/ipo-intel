"""Provenance primitives: every stored value must say where it came from and what kind of claim it is.

The platform distinguishes six data classes (Blueprint §9). Nothing downstream may silently
upgrade a value's class: a third-party number stays third-party even after it is cleaned, and a
value derived from it is "derived" with a pointer to its inputs.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from pathlib import Path


class DataClass(str, Enum):
    OFFICIAL = "official"              # exchange / SEBI / company filing, read directly
    THIRD_PARTY = "third_party"        # aggregator, vendor, academic dataset
    DERIVED = "derived"                # computed by our code from stored inputs (reproducible)
    AI_INTERPRETATION = "ai_interpretation"  # LLM-produced judgement or extraction not yet verified
    ESTIMATE = "estimate"              # model output / forecast
    UNVERIFIED = "unverified"          # claim with no corroboration (news rumour, GMP, forum)


class Reliability(str, Enum):
    A = "A"  # primary official source
    B = "B"  # reputable secondary source with known methodology
    C = "C"  # secondary source, methodology unknown / scraped
    D = "D"  # unofficial, noisy, or manipulable signal (e.g. grey market premium)


@dataclass(frozen=True)
class Source:
    source_id: str
    name: str
    publisher: str
    url: str
    data_class: DataClass
    reliability: Reliability
    license: str
    retrieved_at: str
    published_at: str | None = None
    sha256: str | None = None
    notes: str = ""
    upstream: tuple[str, ...] = field(default_factory=tuple)  # where the publisher got it

    def to_json(self) -> dict:
        d = asdict(self)
        d["data_class"] = self.data_class.value
        d["reliability"] = self.reliability.value
        d["upstream"] = list(self.upstream)
        return d


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class SourceRegistry:
    """Append-only JSONL registry. In production this is the `source` table (db/schema.sql)."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def register(self, src: Source) -> Source:
        existing = {s["source_id"]: s for s in self.all()}
        if src.source_id in existing and existing[src.source_id].get("sha256") == src.sha256:
            return src
        with open(self.path, "a") as f:
            f.write(json.dumps(src.to_json()) + "\n")
        return src

    def all(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]


def as_of(d: date | datetime | str) -> str:
    return d if isinstance(d, str) else d.isoformat()
