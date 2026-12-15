"""Best-effort, conservative parse of restated financial summary tables. A row is emitted only when its label maps to a
canonical item AND its number of numeric columns equals the number of period headers found above it. Units come from the
table's own caption or are 'unknown'. No number is ever inferred."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .offer_terms import _MONTHS
from .textutil import collapse_ws, unit_label
from .types import SectionSpan

_ITEMS: list[tuple[str, str, re.Pattern[str]]] = [
    ("revenue_from_operations", "pl", re.compile(r"revenue from operations(?: \(net\))?|net sales|total revenue from operations|income from operations")),
    ("other_income", "pl", re.compile(r"other income")),
    ("total_income", "pl", re.compile(r"total income|total revenue")),
    ("employee_expense", "pl", re.compile(r"employee benefits? expenses?|employee costs?")),
    ("finance_costs", "pl", re.compile(r"finance costs?")),
    ("depreciation", "pl", re.compile(r"depreciation(?: and|&) amorti[sz]ation(?: expenses?)?|depreciation")),
    ("ebitda", "pl", re.compile(r"ebitda")),
    ("pbt", "pl", re.compile(r"(?:restated )?(?:profit|loss|profit/\s?\(loss\)|profit / \(loss\))(?: / \(loss\))? before tax")),
    ("tax", "pl", re.compile(r"total tax expenses?")),
    ("pat", "pl", re.compile(r"(?:restated )?(?:profit|profit/\s?\(loss\)|profit / \(loss\)|loss) for the (?:year|period|year/period|period/year)(?: \(a\))?|(?:restated )?profit after tax|net profit after tax")),
    ("total_assets", "bs", re.compile(r"total assets")),
    ("net_worth", "bs", re.compile(r"net worth|total equity")),
    ("total_borrowings", "bs", re.compile(r"total borrowings")),
    ("cash_and_equivalents", "bs", re.compile(r"cash and cash equivalents")),
    ("trade_receivables", "bs", re.compile(r"trade receivables")),
    ("inventories", "bs", re.compile(r"inventories")),
    ("cfo", "cf", re.compile(r"net cash (?:flows? )?(?:generated )?(?:from|used in|\(used in\)/ ?generated from|from/\(used in\))[^0-9]{0,40}operating activities|net cash (?:flow )?from operating activities")),
]
_NUMTOK = r"\(?-?\d[\d,]*(?:\.\d+)?\)?|-"
_ROW = re.compile(rf"^(?P<label>[A-Za-z(][^\d]{{2,120}}?)\s+(?:(?:Note|Annexure)\s+\S+\s+|[IVXL]{{1,6}}\s+)?(?P<nums>(?:(?:{_NUMTOK})\s+){{1,9}}(?:{_NUMTOK}))\s*$")
_DATE = re.compile(r"(?:(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})|(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|October|November|December),?\s+(\d{4}))", re.I)
_UNIT_CAP = re.compile(r"(?:in|amounts? (?:are )?in)\s*(?:the )?(?:[₹`@&]|rs\.?|inr|rupees|indian rupees)?\s*(?:in\s+)?(million|millions|lakhs?|lacs?|crores?|billion)|(?:[₹`@&]|rs\.?|inr)\s*(?:in\s+)?(million|millions|lakhs?|lacs?|crores?)", re.I)


@dataclass
class FinHit:
    line_item: str
    statement: str
    value: float | None
    unit: str
    page: int
    quote: str
    period_label: str | None
    period_end: date | None
    period_index: int
    consolidated: bool | None
    confidence: float = 0.6


def _num(tok: str) -> float | None:
    if tok == "-":
        return None
    neg = tok.startswith("(") or tok.startswith("-")
    try:
        v = float(tok.strip("()-").replace(",", ""))
    except ValueError:
        return None
    return -v if neg else v


def _canon(label: str) -> tuple[str, str] | None:
    l = collapse_ws(label.lower())
    l = re.sub(r"^\(?(?:[ivx]+|[a-z]|\d+)\)[\s.]*|^(?:[ivx]+|\d+)\.\s+", "", l)
    l = re.sub(r"\s*\((?:[a-z+\-]{1,6}|[ivx]+)\)$", lambda m: m.group(0) if m.group(0).strip() == "(a)" else "", l).strip(" :.-")
    for item, st, pat in _ITEMS:
        if pat.fullmatch(l):
            return item, st
    return None


def _header_periods(lines: list[str], idx: int) -> list[tuple[str | None, date | None]]:
    win = " ".join(lines[max(0, idx - 28): idx])
    ds = []
    for m in _DATE.finditer(win):
        try:
            if m.group(1):
                ds.append(date(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2))))
            else:
                ds.append(date(int(m.group(6)), _MONTHS[m.group(5).lower()], int(m.group(4))))
        except ValueError:
            pass
    if ds:
        return [(f"FY{d.year}" if (d.month, d.day) == (3, 31) else None, d) for d in ds]
    yrs = re.findall(r"\b(?:Fiscal|FY|Fiscal Year)\s*(20\d\d|19\d\d)\b", win, re.I) or re.findall(r"\b(20\d\d|19\d\d)\b", win)
    return [(f"FY{y}" if re.search(r"march|fiscal|fy|financial year", win, re.I) else str(y), None) for y in yrs]


def extract_tables(pages: list[str], sections: list[SectionSpan]) -> tuple[list[FinHit], dict[str, int]]:
    secs = {s.key: s for s in sections}
    ranges: list[tuple[int, int]] = []
    if "summary" in secs:
        s = secs["summary"]
        ranges.append((s.page_start, min(s.page_end, s.page_start + 40)))
    if "restated_financials" in secs:
        s = secs["restated_financials"]
        ranges.append((s.page_start, min(s.page_end, s.page_start + 45)))
    stats = {"rows_matched": 0, "skipped_column_mismatch": 0}
    hits: list[FinHit] = []
    seen: set[tuple] = set()
    for a, b in ranges:
        for pg in range(a, b + 1):
            lines = [collapse_ws(x) for x in re.sub(r"\(cid:\d+\)", " ", pages[pg - 1].replace("|", "  ")).split("\n")]
            lines = [x for x in lines if x and x != "None"]
            unit = "unknown"
            for ln in lines[:12]:
                mu = _UNIT_CAP.search(ln)
                if mu:
                    unit = unit_label(mu.group(1) or mu.group(2)) or "unknown"
                    break
            title = " ".join(lines[:6]).lower()
            consolidated = True if "consolidated" in title and "unconsolidated" not in title else (
                False if re.search(r"standalone|stand-alone|unconsolidated", title) else None)
            for i, ln in enumerate(lines):
                m = _ROW.match(ln)
                if not m:
                    continue
                c = _canon(m.group("label"))
                if not c:
                    continue
                toks = m.group("nums").split()
                stats["rows_matched"] += 1
                per = _header_periods(lines, i)
                if len(per) != len(toks):
                    stats["skipped_column_mismatch"] += 1
                    continue
                for k, (tok, (lab, d)) in enumerate(zip(toks, per)):
                    key = (c[0], k, consolidated, lab, d, unit)
                    if key in seen:
                        continue
                    seen.add(key)
                    hits.append(FinHit(c[0], c[1], _num(tok), unit, pg, ln, lab, d, k, consolidated, 0.6 if unit != "unknown" else 0.45))
    return hits, stats
