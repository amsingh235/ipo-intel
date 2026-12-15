"""ICDR section segmentation for Indian DRHP/RHP/prospectus text.

Three signals are combined:
  (a) the printed table of contents, with the printed-page -> PDF-page offset calibrated by voting against
      headings actually found in the body;
  (b) heading lines in the body ('SECTION III - RISK FACTORS', 'OBJECTS OF THE ISSUE', ...), including the
      older 'ISSUE' wording and running headers that repeat on every page of a chapter;
  (c) ordering constraints (ICDR order, with a few vintage-dependent swaps) enforced by a weighted
      longest-non-decreasing-subsequence over all candidates.
Every span carries a confidence in [0, 1] and the list of signals that supported it.
"""
from __future__ import annotations

import itertools
import re
from collections import Counter
from dataclasses import dataclass, field

from .sections import (ORDER, ORDER_SWAPS, SECTION_TITLES, clean_heading_line, is_toc_line, match_heading)
from .types import SectionSpan

_KEYWORDS = ("RISK", "SUMMARY", "OFFER", "ISSUE", "CAPITAL", "OBJECT", "BASIS", "INDUSTRY", "BUSINESS", "REGULATION",
             "HISTORY", "MANAGEMENT", "PROMOTER", "GROUP", "DIVIDEND", "FINANCIAL", "INDEBTEDNESS", "LITIGATION",
             "APPROVALS", "DISCLOSURE", "STRUCTURE", "PROCEDURE", "ARTICLES", "CONTRACTS", "DECLARATION", "DEFINITION",
             "GENERAL", "TAX", "FORWARD", "PRESENTATION", "TERMS", "USE OF", "CONVENTION", "AUDITOR", "STATEMENTS", "PROCEEDS")
LATE_ONLY = {"declaration": 0.80, "material_contracts": 0.55, "articles": 0.5, "offer_procedure": 0.45}
EARLY_ONLY = {"definitions": 0.25, "risk_factors": 0.6, "summary": 0.5, "the_offer": 0.6}


@dataclass
class _Cand:
    key: str
    page: int                        # 1-based
    score: float
    title: str
    signals: list[str] = field(default_factory=list)


def _nonempty_lines(text: str) -> list[str]:
    return [ln for ln in (x.strip() for x in text.split("\n")) if ln]


def _is_upper(line: str) -> bool:
    letters = [c for c in line if c.isalpha()]
    return bool(letters) and all(c.isupper() for c in letters)


def _scan_page(lines: list[str]) -> tuple[list[tuple[str, str, int, bool, bool, int]], list[tuple[str, int, str | None]]]:
    """-> (heading hits, toc entries). hit = (key, title, tier, had_prefix, upper, rank). toc = (title, page, key)."""
    hits: list[tuple[str, str, int, bool, bool, int]] = []
    toc: list[tuple[str, int, str | None]] = []
    for rank, ln in enumerate(lines):
        if len(ln) > 160:
            continue
        te = is_toc_line(ln)
        if te is not None:
            m = match_heading(te[0])
            toc.append((te[0], te[1], m[0] if m else None))
            continue
        up = ln.upper()
        if len(ln) > 120 or not any(k in up for k in _KEYWORDS):
            continue
        m = match_heading(ln)
        if m:
            hits.append((m[0], clean_heading_line(ln)[0], m[1], m[2], _is_upper(ln), rank))
    return hits, toc


def _calibrate(toc_entries: dict[str, list[tuple[int, int]]], cands: dict[str, list[_Cand]]) -> list[int]:
    """Printed->PDF page offsets supported by >=2 distinct keys (offset = pdf_page - printed_page)."""
    votes: dict[int, set[str]] = {}
    for key, entries in toc_entries.items():
        for printed, _tier in entries:
            for c in cands.get(key, []):
                off = c.page - printed
                votes.setdefault(off, set()).add(key)
    # offsets within +-1 are merged into the best-supported neighbour
    ranked = sorted(votes.items(), key=lambda kv: (-len(kv[1]), abs(kv[0])))
    chosen: list[int] = []
    for off, keys in ranked:
        if len(keys) < 2:
            continue
        if any(abs(off - c) <= 1 for c in chosen):
            continue
        chosen.append(off)
        if len(chosen) >= 3:
            break
    return chosen


def _order_variants() -> list[list[str]]:
    out: list[list[str]] = []
    for mask in itertools.product([0, 1], repeat=len(ORDER_SWAPS)):
        o = list(ORDER)
        for use, (a, b) in zip(mask, ORDER_SWAPS):
            if use:
                ia, ib = o.index(a), o.index(b)
                o[ia], o[ib] = o[ib], o[ia]
        out.append(o)
        # dividend policy sits before or after the financial statements depending on the issuer
        alt = [k for k in o if k != "dividend_policy"]
        alt.insert(alt.index("restated_financials") + 1, "dividend_policy")
        out.append(alt)
    return out


def _best_chain(cands: dict[str, list[_Cand]], order: list[str]) -> tuple[float, list[_Cand]]:
    flat: list[tuple[int, _Cand]] = [(r, c) for r, k in enumerate(order) for c in cands.get(k, [])]
    best: list[float] = []
    prev: list[int] = []
    for i, (ri, ci) in enumerate(flat):
        b, p = ci.score, -1
        for j in range(i):
            rj, cj = flat[j]
            if rj < ri and cj.page <= ci.page and best[j] + ci.score > b:
                b, p = best[j] + ci.score, j
        best.append(b)
        prev.append(p)
    if not flat:
        return 0.0, []
    end = max(range(len(flat)), key=lambda i: best[i])
    chain: list[_Cand] = []
    i = end
    while i >= 0:
        chain.append(flat[i][1])
        i = prev[i]
    return best[end], chain[::-1]


def segment_pages(pages: list[str]) -> list[SectionSpan]:
    n = len(pages)
    if n == 0:
        return []
    page_lines = [_nonempty_lines(p) for p in pages]
    hits_by_page: list[list[tuple[str, str, int, bool, bool, int]]] = []
    toc_by_page: list[list[tuple[str, int, str | None]]] = []
    for lines in page_lines:
        h, t = _scan_page(lines)
        hits_by_page.append(h)
        toc_by_page.append(t)

    # --- table-of-contents pages and entries
    toc_pages: set[int] = set()
    toc_entries: dict[str, list[tuple[int, int]]] = {}
    for i in range(n):
        t = toc_by_page[i]
        keyed = [e for e in t if e[2]]
        if len(t) >= 6 and len(keyed) >= 3 or len(keyed) >= 5:
            toc_pages.add(i + 1)
            for title, printed, key in keyed:
                m = match_heading(title)
                toc_entries.setdefault(key or "", []).append((printed, m[1] if m else 2))
    # index-like pages (many distinct section headings listed with no body) are not chapter starts
    index_pages = {i + 1 for i in range(n) if len({h[0] for h in hits_by_page[i]}) >= 5}

    # --- heading candidates (run-start only; running headers add a little corroboration)
    cands: dict[str, list[_Cand]] = {}
    present: dict[str, set[int]] = {}
    for i in range(n):
        pg = i + 1
        if pg in toc_pages:
            continue
        for key, title, tier, had, upper, rank in hits_by_page[i]:
            present.setdefault(key, set()).add(pg)
    for key, pgs in present.items():
        if key in LATE_ONLY and True:
            pgs = {p for p in pgs if p >= LATE_ONLY[key] * n}
        if key in EARLY_ONLY:
            pgs = {p for p in pgs if p <= EARLY_ONLY[key] * n}
        for pg in sorted(pgs):
            run = 1
            while pg + run in pgs:
                run += 1
            if pg - 1 in pgs:
                continue                      # not the start of a run
            best = None
            for key2, title, tier, had, upper, rank in hits_by_page[pg - 1]:
                if key2 != key:
                    continue
                s = (0.45 if tier == 1 else 0.25) + (0.1 if had else 0) + (0.1 if rank <= 4 else 0)
                s += 0.1 if upper else -0.05
                s -= 0.1 if rank > 25 else 0
                s -= 0.3 if pg in index_pages else 0      # contents list of a part divider, not a chapter start
                if best is None or s > best[0]:
                    best = (s, title)
            assert best is not None
            sc = best[0] + 0.05 * min(run - 1, 4)
            cands.setdefault(key, []).append(_Cand(key, pg, sc, best[1], ["heading"] + (["running_header"] if run > 1 else [])))

    # --- calibrate TOC offsets, add TOC corroboration / TOC-only candidates
    offsets = _calibrate(toc_entries, cands)
    if offsets:
        for key, entries in toc_entries.items():
            if not key:
                continue
            preds = sorted({p + o for p, _ in entries for o in offsets if 1 <= p + o <= n})
            kc = cands.setdefault(key, [])
            for c in kc:
                d = min((abs(c.page - p) for p in preds), default=99)
                if d <= 1:
                    c.score += 0.45
                    c.signals.append("toc")
                elif d <= 3:
                    c.score += 0.2
                    c.signals.append("toc_near")
                elif preds:
                    c.score -= 0.15
            if key in ORDER and not any(min((abs(c.page - p) for p in preds), default=99) <= 3 for c in kc):
                # TOC says it's there but no heading found nearby: place it at the printed position, low confidence
                p = min(preds, key=lambda q: abs(q - (entries[0][0] + offsets[0]))) if preds else None
                if p and p not in toc_pages:
                    kc.append(_Cand(key, p, 0.3, SECTION_TITLES.get(key, key), ["toc_only"]))

    # --- ordering constraints
    best_total, chain = -1.0, []
    for order in _order_variants():
        tot, ch = _best_chain(cands, order)
        if tot > best_total + 1e-9:
            best_total, chain = tot, ch
    chain = [c for c in chain if c.score >= 0.3]

    spans: list[SectionSpan] = []
    first_start = chain[0].page if chain else n + 1
    # cover: everything before the first table of contents / section
    cover_end = min([first_start - 1, (min(toc_pages) - 1) if toc_pages else n]) if True else 1
    cover_end = max(1, min(cover_end, n))
    head = " ".join(page_lines[0][:40]).upper() if page_lines[0] else ""
    cover_conf = 0.9 if re.search(r"PROSPECTUS|RED HERRING|DRAFT|OFFER DOCUMENT|DRHP|RHP", head) else 0.4
    spans.append(SectionSpan(key="cover", title=SECTION_TITLES["cover"], page_start=1, page_end=cover_end,
                             confidence=cover_conf, signals=["position"]))
    for idx, c in enumerate(chain):
        if c.key.startswith("_") or c.key == "cover":
            continue
        skip = {"dividend_policy"} if c.key == "restated_financials" else set()
        nxt = next((d.page for d in chain[idx + 1:] if d.page >= c.page and d.key not in skip), None)
        # same-page successors: the section is at least its own start page
        end = n if nxt is None else (nxt - 1 if nxt > c.page else c.page)
        if c.key == "dividend_policy":
            end = min(end, c.page + 2)       # short chapter; never swallow the statements that follow it
        title = c.title.title() if c.title.isupper() else c.title
        spans.append(SectionSpan(key=c.key, title=title or SECTION_TITLES.get(c.key, c.key), page_start=c.page,
                                 page_end=max(c.page, min(end, n)), confidence=round(min(1.0, c.score), 3),
                                 signals=c.signals))
    return spans
