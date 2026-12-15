"""Quote verification against page texts: exact -> normalised -> fuzzy, given page first, then +-2 pages, then the
whole document. Pure functions over {page_no: text}; the DB-facing wrapper lives in service.py."""
from __future__ import annotations

import re

from rapidfuzz import fuzz

from .textutil import collapse_ws, norm_compact
from .types import QuoteCheck

FUZZY_THRESHOLD = 0.90          # partial-ratio on compacted text needed to call a quote 'found'
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
MIN_COMPACT_LEN = 8             # shorter quotes are matched exactly only


def _try_exact(q: str, text: str) -> bool:
    return q in text or collapse_ws(q) in collapse_ws(text)


def _compact(p: int, pages: dict[int, str], compact: dict[int, str]) -> str:
    c = compact.get(p)
    if c is None:
        c = compact[p] = norm_compact(re.sub(r"\|None(?=\||\s|$)", "|", pages[p]))
    return c


def _digits(s: str) -> list[str]:
    """Numeric tokens of a string with separators removed ('1,234.50' -> '1234.50')."""
    return [m.replace(",", "") for m in _NUM.findall(s)]


def _numbers_present(q: str, text_compact: str) -> bool:
    """Every number in the quote must appear verbatim in the page (a fuzzy match may not change a figure)."""
    hay = text_compact.replace(",", "")
    return all(d in hay for d in _digits(q))


def _scan(q: str, qc: str, stages: list[list[int]], pages: dict[int, str], compact: dict[int, str]) -> QuoteCheck | None:
    for nos in stages:                      # exact
        for p in nos:
            if _try_exact(q, pages[p]):
                return QuoteCheck(found=True, page_no=p, score=1.0, method="exact")
    if len(qc) < MIN_COMPACT_LEN:
        return None
    for nos in stages:                      # normalised (case, whitespace, hyphenation, rupee, quotes)
        for p in nos:
            if qc in _compact(p, pages, compact):
                return QuoteCheck(found=True, page_no=p, score=0.99, method="normalized")
    for nos in stages:                      # normalised across a page break
        for p in nos:
            if p + 1 in pages:
                joined = _compact(p, pages, compact)[-len(qc):] + _compact(p + 1, pages, compact)[:len(qc)]
                if qc in joined:
                    return QuoteCheck(found=True, page_no=p, score=0.98, method="normalized")
    return None


def _best_fuzzy(qc: str, nos: list[int], pages: dict[int, str], compact: dict[int, str]) -> tuple[float, int | None]:
    best, best_p = 0.0, None
    for p in nos:
        c = _compact(p, pages, compact)
        if not c:
            continue
        sc = fuzz.partial_ratio(qc, c) / 100.0
        if sc > best:
            best, best_p = sc, p
    return best, best_p


def verify_in_pages(pages: dict[int, str], page_no: int | None, quote: str) -> QuoteCheck:
    q = quote.strip()
    if not q or not pages:
        return QuoteCheck(found=False, page_no=None, score=0.0, method=None)
    qc = norm_compact(q)
    compact: dict[int, str] = {}
    all_nos = sorted(pages)
    stages: list[list[int]] = []
    if page_no is not None and page_no in pages:
        stages.append([page_no])
        stages.append([p for p in range(page_no - 2, page_no + 3) if p != page_no and p in pages])
    rest = [p for p in all_nos if not stages or p not in {x for s in stages for x in s}]
    stages.append(rest)
    hit = _scan(q, qc, stages, pages, compact)
    if hit:
        return hit
    # fuzzy: the first stage that reaches the threshold wins; otherwise report the best score seen (found=False)
    best_s, best_p = 0.0, None
    if len(qc) >= MIN_COMPACT_LEN:
        for nos in stages:
            s_, p_ = _best_fuzzy(qc, nos, pages, compact)
            if p_ is not None and not _numbers_present(q, _compact(p_, pages, compact)):
                s_ = min(s_, FUZZY_THRESHOLD - 0.01)       # a changed figure can never verify
            if s_ > best_s:
                best_s, best_p = s_, p_
            if s_ >= FUZZY_THRESHOLD:
                return QuoteCheck(found=True, page_no=p_, score=round(s_, 4), method="fuzzy")
    return QuoteCheck(found=False, page_no=best_p, score=round(best_s, 4), method="fuzzy" if best_p else None)
