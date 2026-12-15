"""Documents: metadata + sections, page text, stored PDF."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import settings
from ...db import models as m
from ..deps import get_db
from ..schemas import DocumentDetail, PageOut, SectionOut
from .ipos import doc_out

router = APIRouter(prefix="/api/documents", tags=["documents"])


def _doc(db: Session, doc_id: int) -> m.Document:
    d = db.get(m.Document, doc_id)
    if d is None:
        raise HTTPException(404, f"document {doc_id} not found")
    return d


@router.get("/{doc_id}", response_model=DocumentDetail)
def get_document(doc_id: int, db: Session = Depends(get_db)) -> DocumentDetail:
    d = _doc(db, doc_id)
    secs = db.execute(select(m.DocumentSection).where(m.DocumentSection.document_id == doc_id)
                      .order_by(m.DocumentSection.page_start, m.DocumentSection.id)).scalars().all()
    return DocumentDetail(**doc_out(d).model_dump(),
                          sections=[SectionOut(key=s.key, title=s.title, page_start=s.page_start, page_end=s.page_end)
                                    for s in secs])


@router.get("/{doc_id}/pages/{page_no}", response_model=PageOut)
def get_page(doc_id: int, page_no: int, db: Session = Depends(get_db)) -> PageOut:
    _doc(db, doc_id)
    p = db.get(m.DocumentPage, (doc_id, page_no))
    if p is None:
        raise HTTPException(404, f"page {page_no} of document {doc_id} not found")
    return PageOut(page_no=page_no, text=p.text)


@router.get("/{doc_id}/file")
def get_file(doc_id: int, db: Session = Depends(get_db)) -> FileResponse:
    d = _doc(db, doc_id)
    root = settings().documents_dir.resolve()
    candidates = []
    if d.storage_key:
        candidates.append((root / d.storage_key).resolve())
    candidates.append((root / f"{d.sha256}.pdf").resolve())
    for p in candidates:
        if root in p.parents and p.is_file():
            return FileResponse(p, media_type="application/pdf", filename=f"{d.sha256[:12]}.pdf")
    raise HTTPException(404, f"PDF for document {doc_id} is not stored (text pages may still be available)")
