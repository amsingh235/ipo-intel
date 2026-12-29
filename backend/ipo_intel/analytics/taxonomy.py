"""Canonical line-item taxonomy, label aliases, unit normalisation and sector map."""
from __future__ import annotations

import re

# canonical item -> (statement, nature)
LINE_ITEMS: dict[str, tuple[str, str]] = {
    "revenue_from_operations": ("pl", "flow"), "other_income": ("pl", "flow"), "total_income": ("pl", "flow"),
    "cost_of_materials": ("pl", "flow"), "employee_expense": ("pl", "flow"), "ebitda": ("pl", "flow"),
    "depreciation": ("pl", "flow"), "finance_costs": ("pl", "flow"), "pbt": ("pl", "flow"),
    "tax": ("pl", "flow"), "pat": ("pl", "flow"),
    "total_assets": ("bs", "stock"), "net_worth": ("bs", "stock"), "total_borrowings": ("bs", "stock"),
    "cash_and_equivalents": ("bs", "stock"), "trade_receivables": ("bs", "stock"), "inventories": ("bs", "stock"),
    "trade_payables": ("bs", "stock"), "current_liabilities": ("bs", "stock"), "reserves_surplus": ("bs", "stock"),
    "cfo": ("cf", "flow"), "capex": ("cf", "flow"),
    "contingent_liabilities": ("note", "stock"), "related_party_revenue": ("note", "flow"),
}

_ALIASES: dict[str, list[str]] = {
    "revenue_from_operations": ["revenue from operations", "revenue", "revenue from operations (net)", "net sales",
                                "total revenue from operations", "sales", "income from operations",
                                "revenue from operations (gross)", "net revenue"],
    "other_income": ["other income", "other operating income", "total other income"],
    "total_income": ["total income", "total revenue", "total income from operations"],
    "cost_of_materials": ["cost of materials consumed", "cost of goods sold", "cogs", "purchases of stock-in-trade",
                          "cost of materials", "cost of raw materials consumed", "cost of revenue"],
    "employee_expense": ["employee benefits expense", "employee benefit expenses", "employee cost", "employee expenses",
                         "personnel expenses", "staff costs", "employee benefits expenses"],
    "ebitda": ["ebitda", "earnings before interest tax depreciation and amortisation",
               "earnings before interest, taxes, depreciation and amortization", "operating profit", "ebidta"],
    "depreciation": ["depreciation and amortisation expense", "depreciation and amortization expense", "depreciation",
                     "depreciation and amortisation", "depreciation & amortisation expense"],
    "finance_costs": ["finance costs", "finance cost", "interest expense", "interest and finance charges",
                      "borrowing costs", "finance charges"],
    "pbt": ["profit before tax", "profit/(loss) before tax", "profit before tax (pbt)", "pbt",
            "restated profit before tax", "profit / (loss) before tax", "restated profit/(loss) before tax"],
    "tax": ["total tax expense", "tax expense", "income tax expense", "current tax", "provision for tax"],
    "pat": ["restated profit for the year", "restated profit for the period", "profit for the year",
            "profit after tax", "pat", "net profit", "restated profit after tax", "profit for the period",
            "restated profit/(loss) for the year", "restated profit / (loss) for the year", "net profit after tax",
            "profit/(loss) for the year", "restated profit for the year/period", "restated profit/(loss) after tax"],
    "total_assets": ["total assets", "restated total assets"],
    "net_worth": ["net worth", "total equity", "networth", "restated net worth", "shareholders funds",
                  "shareholders' funds", "total shareholders' funds", "net worth as restated", "equity attributable to owners",
                  "total equity attributable to equity holders"],
    "total_borrowings": ["total borrowings", "total borrowing", "borrowings", "total debt", "gross debt",
                         "long term and short term borrowings", "total borrowings (current and non-current)"],
    "cash_and_equivalents": ["cash and cash equivalents", "cash and bank balances", "cash & cash equivalents",
                             "cash and bank balance"],
    "trade_receivables": ["trade receivables", "trade receivable", "receivables", "sundry debtors", "accounts receivable"],
    "inventories": ["inventories", "inventory", "stock-in-trade", "stock in trade"],
    "trade_payables": ["trade payables", "trade payable", "sundry creditors", "accounts payable"],
    "current_liabilities": ["total current liabilities", "current liabilities"],
    "reserves_surplus": ["reserves and surplus", "reserves & surplus", "other equity", "reserves surplus"],
    "cfo": ["net cash flow from operating activities", "net cash generated from operating activities",
            "net cash from operating activities", "cash flow from operating activities", "cfo",
            "net cash flows from/(used in) operating activities", "net cash (used in)/generated from operating activities",
            "net cash generated from/(used in) operating activities"],
    "capex": ["purchase of property, plant and equipment", "capital expenditure", "capex",
              "purchase of property plant and equipment and intangible assets",
              "purchase of property, plant and equipment and intangible assets",
              "payments for property, plant and equipment", "purchase of fixed assets"],
    "contingent_liabilities": ["contingent liabilities", "contingent liabilities and commitments",
                               "claims against the company not acknowledged as debt"],
    "related_party_revenue": ["revenue from related parties", "sales to related parties", "related party revenue",
                              "related party transactions - revenue", "revenue from operations - related parties"],
}


def _norm(label: str) -> str:
    s = label.lower().replace("₹", " ").replace("&", " and ")
    s = re.sub(r"\(\s*(?:rs\.?|inr|amount|in)[^)]*\)", " ", s)      # drop '(₹ in million)' style suffixes
    s = re.sub(r"\(\s*[ivx]+(?:\s*[-+=]\s*[ivx]+)*\s*\)", " ", s)     # drop table numbering '(I)', '(VII + VIII = IX)'
    s = re.sub(r"[^a-z0-9/'(), -]", " ", s)
    return re.sub(r"\s+", " ", s).strip(" :-,.")


ALIAS_MAP: dict[str, str] = {}
for _c, _labels in _ALIASES.items():
    ALIAS_MAP[_c] = _c
    for _l in _labels:
        ALIAS_MAP[_norm(_l)] = _c

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^restated (profit|loss|profit/\(loss\)|profit / \(loss\)).*(year|period|tax)"), "pat"),
    (re.compile(r"^(restated )?(net )?(profit|profit ?/ ?\(loss\)|loss)( \(?after tax\)?)? for the (year|period)( ?/ ?(year|period))?( \(a\))?$"), "pat"),
    (re.compile(r"^depreciation (and|&) amorti[sz]ation( expenses?)?$"), "depreciation"),
    (re.compile(r"^(total )?tax expenses?$"), "tax"),
    (re.compile(r"^(net )?cash.*operating activities"), "cfo"),
    (re.compile(r"^profit.*before.*tax"), "pbt"),
    (re.compile(r"^(total )?equity( attributable to [a-z ]+)?$|^net worth"), "net_worth"),
]


def canonical_line_item(label: str | None) -> str | None:
    """Map a raw label (RHP / Ind-AS variant) to the canonical item, or None if unknown."""
    if not label:
        return None
    if label.strip() in LINE_ITEMS:
        return label.strip()
    n = _norm(label)
    if n in ALIAS_MAP:
        return ALIAS_MAP[n]
    n2 = n.replace("_", " ")
    if n2 in ALIAS_MAP:
        return ALIAS_MAP[n2]
    # Pre-tax lines must never be read as profit after tax. "Before exceptional items (and tax)" variants are
    # intermediate subtotals: left unmapped rather than guessed.
    if re.search(r"\bbefore\b", n) and re.search(r"\bexceptional\b", n):
        return None
    if re.search(r"\bbefore\b.*\btax\b", n):
        return "pbt"
    for pat, c in _PATTERNS:
        if pat.search(n):
            return c
    return None


# ------------------------------------------------------------------------------ units (crore is canonical)
_UNIT_FACTORS = [  # (regex on lowercased unit, factor to crore)
    (r"\bcrores?\b|\bcr\b", 1.0), (r"\blakhs?\b|\blacs?\b", 0.01),
    (r"\bmillions?\b|\bmn\b|\bmio\b", 0.1), (r"\bbillions?\b|\bbn\b", 100.0),
    (r"\bthousands?\b", 1e-4), (r"^(inr|rs\.?|₹|rupees?)$", 1e-7),
]


def unit_factor_to_crore(unit: str | None) -> float | None:
    """Multiplier converting a stated unit to INR crore; None when unknown or ambiguous."""
    if not unit:
        return None
    u = unit.strip().lower().replace("₹", " inr ")
    if "unknown" in u or " or " in u:
        return None
    u = re.sub(r"\s+", " ", u).strip()
    hits = [f for pat, f in _UNIT_FACTORS if re.search(pat, u)]
    if len(set(hits)) == 1:
        return hits[0]
    if not hits and re.fullmatch(r"(inr|rs\.?|rupees?)", u):
        return 1e-7
    return None


def to_crore(value: float | None, unit: str | None) -> float | None:
    """Convert to INR crore; unknown unit gives None (never a guess)."""
    f = unit_factor_to_crore(unit)
    return None if value is None or f is None else value * f


# ------------------------------------------------------------------------------ sectors
SECTORS: dict[str, list[str]] = {
    "Financial Services": ["finance", "financial services", "banks", "bank", "nbfc", "insurance", "capital markets",
                           "asset management", "housing finance", "financials"],
    "Technology": ["technology services", "electronic technology", "information technology", "it services", "software",
                   "it", "saas", "internet"],
    "Healthcare": ["health technology", "health services", "pharmaceuticals", "pharma", "healthcare", "hospitals",
                   "diagnostics", "biotechnology"],
    "Consumer": ["consumer non-durables", "consumer durables", "consumer services", "retail trade", "fmcg",
                 "consumer discretionary", "retail", "consumer staples"],
    "Industrials & Manufacturing": ["producer manufacturing", "industrial services", "capital goods", "engineering",
                                    "industrials", "manufacturing", "construction", "infrastructure"],
    "Materials & Chemicals": ["process industries", "non-energy minerals", "chemicals", "metals and mining",
                              "materials", "specialty chemicals", "cement", "steel"],
    "Energy & Utilities": ["utilities", "energy minerals", "oil and gas", "power", "renewable energy", "energy"],
    "Transportation & Logistics": ["transportation", "logistics", "airlines", "shipping"],
    "Communication & Media": ["communications", "telecom", "media", "entertainment"],
    "Business & Distribution Services": ["commercial services", "distribution services", "trading"],
    "Automobiles": ["automobiles", "auto components", "automotive", "auto"],
    "Real Estate": ["real estate", "realty"],
}

_SECTOR_LOOKUP = {a.lower(): canon for canon, al in SECTORS.items() for a in [canon, *al]}


def canonical_sector(raw: str | None) -> str | None:
    """Map a raw sector/industry label to a canonical Indian-IPO sector; None if unmapped (no guessing)."""
    if not raw or not raw.strip():
        return None
    k = raw.strip().lower()
    if k in _SECTOR_LOOKUP:
        return _SECTOR_LOOKUP[k]
    for alias, canon in sorted(_SECTOR_LOOKUP.items(), key=lambda kv: -len(kv[0])):
        if len(alias) >= 5 and alias in k:
            return canon
    return None


def is_financial_sector(raw: str | None) -> bool | None:
    c = canonical_sector(raw)
    return None if c is None else c == "Financial Services"
