"""Documents service: the BUILD_PLAN §4.1 interface. Every function takes a SQLAlchemy session."""
from __future__ import annotations

import hashlib
import logging
import shutil
from collections import OrderedDict
from pathlib import Path

from sqlalchemy import select

from ..config import settings
from ..db.models import Document, DocumentPage, DocumentSection, ExtractedFact, FinancialLine
from .bm25 import BM25Index, snippet
from .financials import extract_tables
from .offer_terms import extract_terms
from .segmenter import segment_pages
from .types import PageHit, QuoteCheck, SectionSpan
from .verify import verify_in_pages

log = logging.getLogger(__name__)
RULES_VERSION = "rules:v1"
_BM25_CACHE: "OrderedDict[tuple[int, int], BM25Index]" = OrderedDict()


def segment(pages: list[str]) -> list[SectionSpan]:
    """Detect ICDR sections in page texts (see segmenter.py for the three signals)."""
    return segment_pages(pages)


# ------------------------------------------------------------------------------------------ ingestion
def _persist(session, doc: Document, pages: list[str]) -> Document:
    doc.n_pages = len(pages)
    session.add(doc)
    session.flush()
    for i, t in enumerate(pages, 1):
        session.add(DocumentPage(document_id=doc.id, page_no=i, text=t.replace("\x00", ""), ocr=False))
    try:
        spans = segment(pages)
        for sp in spans:
            session.add(DocumentSection(document_id=doc.id, key=sp.key, title=sp.title, page_start=sp.page_start,
                                        page_end=sp.page_end, confidence=sp.confidence))
        doc.status = "parsed"
    except Exception as e:  # noqa: BLE001 - never lose the pages because segmentation failed
        log.exception("segmentation failed")
        doc.status = f"failed:segmentation:{type(e).__name__}"[:20]
    session.flush()
    return doc


def _existing(session, sha: str, ipo_id: int | None) -> Document | None:
    return session.scalars(select(Document).where(Document.sha256 == sha, Document.ipo_id == ipo_id)
                           .order_by(Document.id)).first()


def ingest_pdf(session, *, ipo_id: int | None, path: Path, doc_type: str, url: str | None = None,
               source_id: str | None = None, title: str | None = None) -> Document:
    """Ingest a PDF: sha256 dedupe, copy to documents_dir/<sha>.pdf, one DocumentPage per page, segment."""
    import pymupdf

    path = Path(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    prev = _existing(session, sha, ipo_id)
    if prev:
        return prev
    dest_dir = Path(settings().documents_dir)
    dest = dest_dir / f"{sha}.pdf"
    doc = Document(ipo_id=ipo_id, doc_type=doc_type, title=title or path.stem, url=url, sha256=sha,
                   storage_key=f"{sha}.pdf", status="ingested", source_id=source_id)
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            shutil.copyfile(path, dest)
        with pymupdf.open(path) as pdf:
            pages = [p.get_text("text") for p in pdf]
            # A cut-off download keeps the page tree but loses page contents: refuse it rather than ingest a
            # half-empty document whose missing sections would silently look "not found".
            no_content = sum(1 for p in pdf if not p.get_contents())
        if pages and no_content / len(pages) > 0.25:
            doc.n_pages = len(pages)
            doc.status = "failed:truncated_pdf"
            session.add(doc)
            session.flush()
            log.warning("PDF %s: %d of %d pages have no content stream (truncated download?)", path, no_content, len(pages))
            return doc
    except Exception as e:  # noqa: BLE001
        doc.status = f"failed:{type(e).__name__}"[:20]
        session.add(doc)
        session.flush()
        return doc
    if not any(p.strip() for p in pages):
        doc.n_pages = len(pages)
        doc.status = "failed:no_text_layer"
        session.add(doc)
        session.flush()
        return doc
    return _persist(session, doc, pages)


def ingest_text_pages(session, *, ipo_id: int | None, pages: list[str], doc_type: str, url: str | None = None,
                      source_id: str | None = None, title: str | None = None) -> Document:
    """Same as ingest_pdf for already-extracted text; sha256 is over the page texts."""
    h = hashlib.sha256()
    for p in pages:
        h.update(p.encode("utf-8", "replace"))
        h.update(b"\x0c")
    sha = h.hexdigest()
    prev = _existing(session, sha, ipo_id)
    if prev:
        return prev
    doc = Document(ipo_id=ipo_id, doc_type=doc_type, title=title, url=url, sha256=sha, status="ingested", source_id=source_id)
    if not pages:
        doc.n_pages = 0
        doc.status = "failed:no_pages"
        session.add(doc)
        session.flush()
        return doc
    return _persist(session, doc, pages)


# ------------------------------------------------------------------------------------------ reading
def _pages(session, document_id: int) -> dict[int, str]:
    rows = session.execute(select(DocumentPage.page_no, DocumentPage.text).where(DocumentPage.document_id == document_id)
                           .order_by(DocumentPage.page_no)).all()
    return {r[0]: r[1] for r in rows}


def get_page_text(session, document_id: int, page_no: int) -> str | None:
    return session.scalars(select(DocumentPage.text).where(DocumentPage.document_id == document_id,
                                                           DocumentPage.page_no == page_no)).first()


def search(session, document_id: int, query: str, k: int = 8) -> list[PageHit]:
    """BM25 over the document's pages (index cached in-process)."""
    pages = _pages(session, document_id)
    ck = (document_id, len(pages))
    idx = _BM25_CACHE.get(ck)
    if idx is None:
        idx = BM25Index.build(pages)
        _BM25_CACHE[ck] = idx
        while len(_BM25_CACHE) > 8:
            _BM25_CACHE.popitem(last=False)
    return [PageHit(page_no=p, score=round(s, 4), snippet=snippet(pages[p], query)) for p, s in idx.score(query)[:k]]


def section_text(session, document_id: int, key: str, max_chars: int = 60_000) -> tuple[str, int, int] | None:
    sec = session.scalars(select(DocumentSection).where(DocumentSection.document_id == document_id, DocumentSection.key == key)
                          .order_by(DocumentSection.confidence.desc())).first()
    if sec is None:
        return None
    rows = session.execute(select(DocumentPage.page_no, DocumentPage.text).where(
        DocumentPage.document_id == document_id, DocumentPage.page_no >= sec.page_start,
        DocumentPage.page_no <= sec.page_end).order_by(DocumentPage.page_no)).all()
    out, total = [], 0
    for pn, t in rows:
        chunk = f"[[page {pn}]]\n{t}\n"
        if total + len(chunk) > max_chars:
            out.append(chunk[: max(0, max_chars - total)])
            break
        out.append(chunk)
        total += len(chunk)
    return "".join(out), sec.page_start, sec.page_end


def verify_quote(session, document_id: int, page_no: int | None, quote: str) -> QuoteCheck:
    return verify_in_pages(_pages(session, document_id), page_no, quote)


# ------------------------------------------------------------------------------------------ extraction
def _sections(session, document_id: int) -> list[SectionSpan]:
    return [SectionSpan(key=s.key, title=s.title, page_start=s.page_start, page_end=s.page_end,
                        confidence=min(1.0, max(0.0, s.confidence)))
            for s in session.scalars(select(DocumentSection).where(DocumentSection.document_id == document_id))]


def extract_offer_terms(session, document_id: int) -> list[ExtractedFact]:
    """Rule-based offer terms. 'official' + 'quote_matched' only if verify_quote passes; otherwise 'unverified'."""
    doc = session.get(Document, document_id)
    pmap = _pages(session, document_id)
    if doc is None or not pmap:
        return []
    pages = [pmap[i] for i in sorted(pmap)]
    hits = extract_terms(pages, _sections(session, document_id))
    old = list(session.scalars(select(ExtractedFact).where(
        ExtractedFact.document_id == document_id, ExtractedFact.extracted_by == RULES_VERSION,
        ExtractedFact.superseded_by.is_(None))))
    facts: list[ExtractedFact] = []
    for h in hits:
        qc = verify_in_pages(pmap, h.page, h.quote)
        ok = qc.found
        conf = h.confidence if ok else min(h.confidence, 0.3)
        f = ExtractedFact(ipo_id=doc.ipo_id, document_id=document_id, field=h.field, value=h.value, unit=h.unit,
                          page=qc.page_no if ok and qc.page_no else h.page, quote=h.quote,
                          data_class="official" if ok else "unverified", confidence=conf, extracted_by=RULES_VERSION,
                          verification="quote_matched" if ok else "unverified")
        session.add(f)
        facts.append(f)
    session.flush()
    for o in old:
        o.superseded_by = facts[0].id if facts else -1
    session.flush()
    return facts


def _financial_hits(session, document_id: int):
    """Pure computation (no DB writes): (hits, method) for a document's financial statements."""
    doc = session.get(Document, document_id)
    pmap = _pages(session, document_id)
    if doc is None or not pmap:
        return [], RULES_VERSION
    pages = [pmap[i] for i in sorted(pmap)]
    secs = _sections(session, document_id)
    hits, _stats = extract_tables(pages, secs)
    method = RULES_VERSION
    if not hits:
        # Fallback for layouts extracted one cell per line (see vertical_tables.py). Statement-aware: an item is
        # read only from its own statement; period lengths are recorded so stub periods are never annualised.
        from ..analytics.taxonomy import LINE_ITEMS, canonical_line_item
        from .vertical_tables import extract as vextract
        by = {x.key: x for x in secs}
        ranges = [(by[k].page_start, min(by[k].page_end, by[k].page_start + (40 if k == "summary" else 45)))
                  for k in ("summary", "restated_financials") if k in by]
        for a, b in ranges:
            hits = vextract(pages, (a, b), canonical_line_item, lambda it: LINE_ITEMS.get(it, ("?",))[0])
            if hits:
                break
        if not hits:
            # The section map may not expose the statements (e.g. they sit inside "The Offer" or a section the
            # segmenter did not label): scan the whole document, but only titled *restated* statements.
            hits = vextract(pages, (1, len(pages)), canonical_line_item,
                            lambda it: LINE_ITEMS.get(it, ("?",))[0], require_restated=True)
        method = "rules:v1+vertical"
    return hits, method


def extract_financial_tables(session, document_id: int) -> list[FinancialLine]:
    doc = session.get(Document, document_id)
    pmap = _pages(session, document_id)
    if doc is None or not pmap:
        return []
    hits, method = _financial_hits(session, document_id)
    for old in session.scalars(select(FinancialLine).where(FinancialLine.document_id == document_id,
                                                           FinancialLine.extraction_method.in_((RULES_VERSION, "rules:v1+vertical")))):
        session.delete(old)
    rows: list[FinancialLine] = []
    for h in hits:
        qc = verify_in_pages(pmap, h.page, h.quote)
        ok = qc.found
        r = FinancialLine(ipo_id=doc.ipo_id, document_id=document_id, period_label=h.period_label, period_end=h.period_end,
                          period_index=h.period_index, consolidated=h.consolidated, statement=h.statement,
                          line_item=h.line_item, value=h.value, unit=h.unit, page=h.page, quote=h.quote,
                          period_months=getattr(h, "period_months", None),
                          data_class="official" if ok else "unverified", extraction_method=method,
                          verification="quote_matched" if ok else "unverified", source_id=doc.source_id)
        session.add(r)
        rows.append(r)
    session.flush()
    return rows
