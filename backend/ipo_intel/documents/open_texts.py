"""Open dataset loader: pagewise texts extracted from mainboard DRHP/RHP PDFs (Ghosh et al., CC BY-NC-SA 4.0).

    python -m ipo_intel.documents.open_texts --db-url URL --limit N [--zip PATH]

The zip holds one JSON per document: {"Page_0": [...nested lists of strings, fonts, 'image'/'table' markers...], ...}.
Text strings are kept, font/size lists and markers are dropped, and the page's text appears twice in the raw structure
(raw + cleaned) so exact duplicates inside a page are removed. Documents are ingested with ingest_text_pages().
ipo_id stays None unless the issuer's legal name appears on the first pages AND matches exactly one company with
exactly one IPO row (method 'exact_legal_name_on_first_pages'); the method is recorded in Source.notes.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import zipfile
from pathlib import Path
from typing import Any, Iterator

from sqlalchemy import select

from ..config import ROOT
from ..db import create_all, session_scope
from ..db.models import IPO, Company, Source
from . import service
from .offer_terms import detect_document_kind

log = logging.getLogger(__name__)
DEFAULT_ZIP = ROOT / "data" / "raw" / "ghosh_texts" / "ipo_mainline_txts_extracted.zip"
SOURCE_ID = "ghosh_open_texts_mainline"
DATASET_URL = "https://huggingface.co/datasets/sohomghosh/Indian_IPO_datasets"
LICENCE = "CC BY-NC-SA 4.0"


def _flat(o: Any, out: list[str]) -> None:
    if isinstance(o, str):
        if o.strip() not in ("image", "table"):
            out.append(o)
    elif isinstance(o, list):
        if any(isinstance(x, (int, float)) for x in o):      # font/size descriptors
            return
        for x in o:
            _flat(x, out)


def pages_from_json(d: dict[str, Any]) -> list[str]:
    res: list[str] = []
    for k in sorted(d, key=lambda k: int(k.split("_")[1])):
        seen: set[str] = set()
        parts: list[str] = []
        for el in d[k]:
            out: list[str] = []
            _flat(el, out)
            t = "".join(out).strip()
            if t and t not in seen:
                seen.add(t)
                parts.append(t)
        res.append("\n".join(parts))
    return res


def iter_documents(zip_path: Path = DEFAULT_ZIP) -> Iterator[tuple[str, list[str]]]:
    """Yield (file_name, pages) for every JSON in the zip, in name order."""
    with zipfile.ZipFile(zip_path) as z:
        for info in sorted(z.infolist(), key=lambda i: i.filename):
            if info.filename.endswith(".json"):
                yield Path(info.filename).name, pages_from_json(json.loads(z.read(info)))


def _norm_name(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", s.lower())
    s = re.sub(r"\b(limited|ltd|pvt|private)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def match_ipo(session, pages: list[str]) -> tuple[int | None, str]:
    head = _norm_name(" ".join(pages[:3]))
    cands = []
    for cid, name in session.execute(select(Company.id, Company.legal_name)).all():
        n = _norm_name(name)
        if len(n.split()) >= 2 and not n.startswith("test") and re.search(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", head):
            cands.append(cid)
    if len(cands) != 1:
        return None, f"no unique legal-name match ({len(cands)} candidates)"
    ipos = list(session.scalars(select(IPO.id).where(IPO.company_id == cands[0])))
    if len(ipos) != 1:
        return None, f"company matched but {len(ipos)} IPO rows"
    return ipos[0], "exact_legal_name_on_first_pages"


def ensure_source(session) -> None:
    if session.get(Source, SOURCE_ID) is None:
        session.add(Source(
            source_id=SOURCE_ID, name="Indian IPO datasets: texts extracted from mainboard DRHP/RHP PDFs",
            publisher="Ghosh et al. (Hugging Face: sohomghosh/Indian_IPO_datasets)", url=DATASET_URL,
            data_class="third_party", reliability="B", license=LICENCE,
            notes="Text extracted by dataset authors from SEBI-filed offer documents; extraction noise possible. "
                  "ipo_id linking method: exact_legal_name_on_first_pages (unique company and unique IPO) else left NULL."))
        session.flush()


def ingest(db_url: str, limit: int, zip_path: Path = DEFAULT_ZIP) -> dict[str, int]:
    create_all(db_url)
    stats = {"ingested": 0, "duplicate": 0, "linked": 0, "failed": 0}
    with session_scope(db_url) as s:
        ensure_source(s)
    for n, (name, pages) in enumerate(iter_documents(zip_path)):
        if n >= limit:
            break
        try:
            with session_scope(db_url) as s:
                m = re.search(r"_(D?RHP)\.json$", name)
                dt = m.group(1) if m else {"DRHP": "DRHP", "RHP": "RHP", "prospectus": "prospectus"}.get(
                    detect_document_kind(pages)[0] or "", "other")
                ipo_id, method = match_ipo(s, pages)
                doc = service.ingest_text_pages(s, ipo_id=ipo_id, pages=pages, doc_type=dt, source_id=SOURCE_ID,
                                                title=name, url=DATASET_URL)
                stats["linked" if ipo_id else "ingested"] += 1
                log.info("%s -> document %s (%s, ipo link: %s)", name, doc.id, doc.status, method)
        except Exception:  # noqa: BLE001
            log.exception("failed to ingest %s", name)
            stats["failed"] += 1
    return stats


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db-url", required=True)
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--zip", type=Path, default=DEFAULT_ZIP)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    print(json.dumps(ingest(a.db_url, a.limit, a.zip)))


if __name__ == "__main__":
    main()
