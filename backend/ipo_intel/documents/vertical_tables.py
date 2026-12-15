"""Fallback parser for summary financial tables whose PDF text comes out one cell per line:

    Revenue from operations
    30,137.26
    25,471.67
    87,087.90
    ...

(PyMuPDF produces this for many RHP layouts; the row parser in financials.py expects label + numbers on one line.)

Deterministic: period columns come from the table header ("Three month period ended June 30, 2026", "Fiscal ended
March 31, 2026", "As at March 31, 2026"); a row is emitted only when exactly one value per column follows its label.
Each hit's quote is the label plus its values as printed, so verify_quote can string-match it against the page.
Only labels the analytics taxonomy recognises are emitted. Nothing is inferred or filled.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

_MONTHS = {"three": 3, "six": 6, "nine": 9, "twelve": 12}
_PERIOD = re.compile(
    r"(?P<k>three|six|nine|twelve)\s+months?\s+period\s+ended\s+(?P<d1>[A-Z][a-z]+\s+\d{1,2}\s*,\s*\d{4})"
    r"|(?:fiscal|financial\s+year|year)\s+ended\s+(?P<d2>[A-Z][a-z]+\s+\d{1,2}\s*,\s*\d{4})"
    r"|as\s+at\s+(?P<d3>[A-Z][a-z]+\s+\d{1,2}\s*,\s*\d{4})", re.I)
_NUM = re.compile(r"^\(?-?[\d,]+(?:\.\d+)?\)?$")
_DASH = re.compile(r"^[-–—]$")
_UNIT = re.compile(r"in\s+(?:₹|rs\.?|inr)\s*(million|lakhs?|crores?|billion|thousands?)", re.I)
_TITLE = re.compile(r"statement\s+of\s+(profit\s+and\s+loss|assets\s+and\s+liabilities|cash\s+flows?)|(balance\s+sheet)", re.I)


@dataclass
class VHit:
    line_item: str            # label as printed (canonicalised downstream by the analytics taxonomy)
    statement: str
    value: float | None
    unit: str
    page: int
    quote: str
    period_label: str
    period_end: date | None
    period_index: int
    period_months: int | None  # 3/6/9/12 for flows; None for balance-sheet "as at" columns
    consolidated: bool | None
    confidence: float = 0.6


def _date(s: str) -> date | None:
    try:
        return datetime.strptime(re.sub(r"\s+", " ", s.replace(" ,", ",")).strip(), "%B %d, %Y").date()
    except ValueError:
        return None


def _value(tok: str) -> float | None:
    t = tok.strip()
    if _DASH.match(t):
        return 0.0                    # printed nil
    neg = t.startswith("(") and t.endswith(")")
    try:
        v = float(t.strip("()").replace(",", ""))
    except ValueError:
        return None
    return -v if neg else v


def parse_page(text: str, page_no: int, canon, statement_of=None,
               inherited: tuple[str, str] | None = None) -> tuple[list[VHit], tuple[str, str] | None]:
    """canon: label -> canonical item or None; statement_of: item -> 'pl'|'bs'|'cf'|... (items are emitted only
    on their own statement, so cash-flow working-capital *movements* are never read as balances).
    inherited: (statement, unit) of the previous page, for continuation pages without a title.
    Returns (hits, (statement, unit) for the next page)."""
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n")]
    head = " ".join(lines[:80])
    title = _TITLE.search(head)
    if title:
        word = (title.group(1) or title.group(2)).lower()
        statement = "bs" if word.startswith(("assets", "balance")) else "pl" if word.startswith("profit") else "cf"
        mu = _UNIT.search(head)
        unit = mu.group(1).lower().rstrip("s") if mu else "unknown"
    elif inherited and _PERIOD.search(head):
        statement, unit = inherited
    else:
        return [], None
    periods = []
    for m in _PERIOD.finditer(head):
        if m.group("k"):
            periods.append((m.group(0), _date(m.group("d1")), _MONTHS[m.group("k").lower()]))
        elif m.group("d2"):
            periods.append((m.group(0), _date(m.group("d2")), 12))
        else:
            periods.append((m.group(0), _date(m.group("d3")), None))
    n = len(periods)
    if n < 2:
        return [], None
    consolidated = True if "consolidated" in head.lower() else None
    out: list[VHit] = []
    seen: set[str] = set()
    i = 0
    while i < len(lines):
        label = lines[i]
        item = canon(label) if label and not _NUM.match(label) else None
        if item and statement_of is not None and statement_of(item) != statement:
            item = None
        if not item or item in seen:
            i += 1
            continue
        vals, raw, j = [], [], i + 1
        while j < len(lines) and len(vals) < n:
            tok = lines[j]
            if not tok:
                j += 1
                continue
            if _NUM.match(tok) or _DASH.match(tok):
                vals.append(_value(tok))
                raw.append(tok)
                j += 1
                continue
            break
        if len(vals) == n and all(v is not None for v in vals):
            quote = " ".join([label] + raw)
            for k, ((plabel, pend, months), v) in enumerate(zip(periods, vals)):
                out.append(VHit(label, statement, v, unit, page_no, quote, plabel, pend, k, months, consolidated,
                                0.6 if unit != "unknown" else 0.45))
            seen.add(item)
            i = j
        else:
            i += 1
    return out, (statement, unit)


def extract(pages: list[str], page_range: tuple[int, int], canon, statement_of=None) -> list[VHit]:
    a, b = page_range
    hits: list[VHit] = []
    carry: tuple[str, str] | None = None
    seen_items: set[tuple[str, str]] = set()
    for pg in range(max(1, a), min(len(pages), b) + 1):
        hs, carry = parse_page(pages[pg - 1], pg, canon, statement_of, carry)
        for h in hs:                      # first table wins per (statement, item)
            key = (h.statement, canon(h.line_item))
            if key in seen_items and h.period_index == 0:
                hs = [x for x in hs if canon(x.line_item) != key[1]]
        for h in hs:
            seen_items.add((h.statement, canon(h.line_item)))
        hits.extend(hs)
    return hits
