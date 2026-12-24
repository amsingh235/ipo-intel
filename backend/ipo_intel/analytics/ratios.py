"""Ratio engine: pure functions over financial lines (code, never an LLM). Version 'rat:v1'.

Unit rule: absolute amounts are converted to INR crore only when the unit is known. Ratios whose units
cancel (margins, growth, days, D/E ...) are still computed when every input shares the same *unknown* unit
string, so a ratio is never built from mixed or unrelated units. Periods: annual (12 months, or months unknown)
only; stub periods are ignored. Period order: ascending `period_index` (0 = latest), else period_end, else label.
Where several statements exist for one item/period, consolidated is preferred over unknown over standalone.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Sequence

from ipo_intel.analytics.taxonomy import LINE_ITEMS, canonical_line_item, to_crore
from ipo_intel.analytics.types import FinancialLineLike, RatioValue

RATIO_VERSION = "rat:v1"
DAYS = 365.0


@dataclass(frozen=True)
class Amt:
    raw: float
    unit_key: str
    cr: float | None


@dataclass
class Period:
    key: str
    label: str


class Table:
    """Items x periods lookup built from lines."""

    def __init__(self, lines: Sequence[FinancialLineLike]):
        self.periods: list[Period] = []
        self.data: dict[str, dict[str, Amt]] = {}
        self.lines: dict[tuple[str, str], FinancialLineLike] = {}
        order: dict[str, tuple] = {}
        rank: dict[tuple[str, str], int] = {}
        cands: list[tuple[str, str, str, tuple, FinancialLineLike, Amt]] = []
        flow_keys: set[str] = set()
        flow_labelled: set[str] = set()
        # Fiscal year-end (month, day) shared by the 12-month periods of this set, when they all agree.
        ye = {(pe.month, pe.day) for ln in lines if getattr(ln, "period_months", None) == 12
              and (pe := getattr(ln, "period_end", None)) is not None}
        fy_end = next(iter(ye)) if len(ye) == 1 else None
        for ln in lines:
            item = canonical_line_item(getattr(ln, "line_item", None))
            val = getattr(ln, "value", None)
            if item is None or val is None or (isinstance(val, float) and math.isnan(val)):
                continue
            months = getattr(ln, "period_months", None)
            if months not in (None, 12):
                continue
            pe0 = getattr(ln, "period_end", None)
            if months is None and fy_end is not None and pe0 is not None and (pe0.month, pe0.day) != fy_end:
                continue                  # length unknown and not on the fiscal year-end: a stub, never an annual period
            pi, pl, pe = (getattr(ln, a, None) for a in ("period_index", "period_label", "period_end"))
            if pi is not None:
                key, sk, label = f"p{pi}", (0, pi), (pl or f"p{pi}")
            elif pe is not None:
                key, sk, label = pe.isoformat(), (1, -pe.toordinal()), (pl or pe.isoformat())
            elif pl:
                key, sk, label = pl, (2, tuple(-ord(c) for c in pl)), pl
            else:
                continue
            unit = getattr(ln, "unit", None) or "unknown"
            amt = Amt(float(val), unit.strip().lower(), to_crore(float(val), unit))
            if LINE_ITEMS.get(item, ("", ""))[1] == "flow":
                flow_keys.add(key)
            cands.append((item, key, label, sk, ln, amt))
        # A period carrying no annual flow line (P&L / cash flow) is a balance-sheet-only stub (e.g. "AS AT 30 June"
        # whose P&L is a 3-month period): it must not become the latest annual period. Only applies when some
        # period does have flow lines, so old all-unknown data keeps its behaviour.
        for item, key, label, sk, ln, amt in cands:
            if flow_keys and key not in flow_keys:
                continue
            cons = getattr(ln, "consolidated", None)
            r = 2 if cons is True else 1 if cons is None else 0
            if rank.get((item, key), -1) >= r:
                continue
            rank[(item, key)] = r
            self.data.setdefault(item, {})[key] = amt
            self.lines[(item, key)] = ln
            order[key] = sk
            existing = next((p for p in self.periods if p.key == key), None)
            if existing is None:
                self.periods.append(Period(key, label))
            elif LINE_ITEMS.get(item, ("", ""))[1] == "flow" and key not in flow_labelled:
                existing.label = label  # prefer the P&L / cash-flow label ("YEAR ENDED ...") over "AS AT ..."
            if LINE_ITEMS.get(item, ("", ""))[1] == "flow":
                flow_labelled.add(key)
        self.periods.sort(key=lambda p: order[p.key])

    def get(self, item: str, i: int) -> Amt | None:
        """Amount of `item` in the i-th period (0 = latest), with documented derivations."""
        if i >= len(self.periods):
            return None
        k = self.periods[i].key
        a = self.data.get(item, {}).get(k)
        if a is not None:
            return a
        if item == "revenue_from_operations":
            d = self.data
            return combine([(1, d.get("total_income", {}).get(k)), (-1, d.get("other_income", {}).get(k))])
        if item == "total_income":
            d = self.data
            return combine([(1, d.get("revenue_from_operations", {}).get(k)), (1, d.get("other_income", {}).get(k))])
        if item == "ebitda":
            return combine([(1, self.data.get("pbt", {}).get(k)), (1, self.data.get("finance_costs", {}).get(k)),
                            (1, self.data.get("depreciation", {}).get(k))])
        return None

    def revenue(self, i: int) -> tuple[Amt | None, str]:
        a = self.get("revenue_from_operations", i)
        if a is not None:
            return a, "revenue_from_operations"
        return self.get("total_income", i), "total_income"


def combine(terms: list[tuple[int, Amt | None]]) -> Amt | None:
    """Signed sum of amounts, only if all are present and share a basis."""
    if any(a is None for _, a in terms):
        return None
    amts = [(s, a) for s, a in terms if a is not None]
    if all(a.cr is not None for _, a in amts):
        v = sum(s * (a.cr or 0.0) for s, a in amts)
        return Amt(v, "inr crore", v)
    if len({a.unit_key for _, a in amts}) == 1:
        v = sum(s * a.raw for s, a in amts)
        return Amt(v, amts[0][1].unit_key, None)
    return None


def pair(a: Amt | None, b: Amt | None) -> tuple[float, float] | None:
    if a is None or b is None:
        return None
    if a.cr is not None and b.cr is not None:
        return a.cr, b.cr
    if a.unit_key == b.unit_key:
        return a.raw, b.raw
    return None


def _rv(value: float | None, formula: str, inputs: dict[str, Any], period: str | None, missing: list[str],
        unit: str, note: str | None = None) -> RatioValue:
    if value is not None and (math.isnan(value) or math.isinf(value)):
        value, note = None, "non-finite result"
    return RatioValue(value=value, formula=formula, inputs=inputs, period=period, missing=missing, unit=unit, note=note)


def _missing(t: Table, items: list[tuple[str, int]]) -> list[str]:
    out = []
    for it, i in items:
        have = t.revenue(i)[0] if it == "revenue" else t.get(it, i)
        if have is None:
            out.append(it if i == 0 else f"{it}[prev{i}]")
    return out


def _lbl(t: Table, i: int) -> str | None:
    return t.periods[i].label if i < len(t.periods) else None


def _basis(*amts: Amt | None) -> str:
    return "inr_crore" if all(a is not None and a.cr is not None for a in amts) else "same_unit_raw"


# ------------------------------------------------------------------------------ growth
def _series(t: Table, item: str) -> list[tuple[int, Amt]]:
    out = []
    for i in range(len(t.periods)):
        a = t.revenue(i)[0] if item == "revenue" else t.get(item, i)
        if a is not None:
            out.append((i, a))
    return out


def growth_yoy(t: Table, item: str) -> RatioValue:
    f = f"{item}[latest]/{item}[prior] - 1"
    a, b = t.revenue(0)[0] if item == "revenue" else t.get(item, 0), t.revenue(1)[0] if item == "revenue" else t.get(item, 1)
    miss = _missing(t, [(item, 0), (item, 1)])
    p = pair(a, b)
    if miss or p is None:
        return _rv(None, f, {}, _lbl(t, 0), miss or [f"{item}: incompatible units"], "fraction")
    (x, y) = p
    if y <= 0:
        return _rv(None, f, {"latest": x, "prior": y, "basis": _basis(a, b)}, _lbl(t, 0), [], "fraction",
                   "prior-period base is not positive; growth undefined")
    return _rv(x / y - 1, f, {"latest": x, "prior": y, "basis": _basis(a, b)}, f"{_lbl(t, 1)}->{_lbl(t, 0)}", [], "fraction")


def cagr(t: Table, item: str, max_years: int = 3) -> RatioValue:
    f = f"({item}[latest]/{item}[oldest])^(1/n_years) - 1"
    s = _series(t, item)
    if len(s) < 2 or s[0][0] != 0:
        return _rv(None, f, {}, _lbl(t, 0), [f"{item}: need latest + >=1 earlier annual period"], "fraction")
    i_old, old = s[min(len(s) - 1, max_years)]
    p = pair(s[0][1], old)
    n = i_old - 0
    if p is None:
        return _rv(None, f, {}, _lbl(t, 0), [f"{item}: incompatible units"], "fraction")
    if p[0] <= 0 or p[1] <= 0:
        return _rv(None, f, {"latest": p[0], "oldest": p[1], "n_years": n}, _lbl(t, 0), [], "fraction",
                   "CAGR undefined for non-positive endpoints")
    return _rv((p[0] / p[1]) ** (1 / n) - 1, f, {"latest": p[0], "oldest": p[1], "n_years": n, "basis": _basis(s[0][1], old)},
               f"{_lbl(t, i_old)}->{_lbl(t, 0)}", [], "fraction", "assumes consecutive annual periods")


# ------------------------------------------------------------------------------ margins & returns
def margin(t: Table, item: str, name: str) -> RatioValue:
    f = f"{item} / revenue"
    num, (rev, rb) = t.get(item, 0), t.revenue(0)
    miss = [m for m in _missing(t, [(item, 0)]) ] + (["revenue"] if rev is None else [])
    p = pair(num, rev)
    if miss or p is None:
        return _rv(None, f, {}, _lbl(t, 0), miss or ["incompatible units"], "fraction")
    if p[1] <= 0:
        return _rv(None, f, {"revenue": p[1]}, _lbl(t, 0), [], "fraction", "revenue not positive")
    series = {}
    for i in range(len(t.periods)):
        n_, (r_, _) = t.get(item, i), t.revenue(i)
        q = pair(n_, r_)
        series[t.periods[i].label] = (q[0] / q[1]) if q and q[1] > 0 else None
    note = None if rb == "revenue_from_operations" else "revenue_from_operations missing; total_income used as denominator"
    return _rv(p[0] / p[1], f, {item: p[0], "revenue": p[1], "revenue_basis": rb, "basis": _basis(num, rev), "series": series},
               _lbl(t, 0), [], "fraction", note)


def _ebit(t: Table, i: int) -> Amt | None:
    return combine([(1, t.get("pbt", i)), (1, t.get("finance_costs", i))])


def roe(t: Table) -> RatioValue:
    f = "pat / average(net_worth[latest], net_worth[prior])  (closing net worth if prior unavailable)"
    pat, nw0, nw1 = t.get("pat", 0), t.get("net_worth", 0), t.get("net_worth", 1)
    miss = _missing(t, [("pat", 0), ("net_worth", 0)])
    if miss:
        return _rv(None, f, {}, _lbl(t, 0), miss, "fraction")
    avg_nw = combine([(1, nw0), (1, nw1)]) if nw1 is not None else None
    denom, note = nw0, "closing net worth used (no prior-period net worth)"
    if avg_nw is not None:
        denom, note = Amt(avg_nw.raw / 2, avg_nw.unit_key, None if avg_nw.cr is None else avg_nw.cr / 2), None
    p = pair(pat, denom)
    if p is None:
        return _rv(None, f, {}, _lbl(t, 0), ["incompatible units"], "fraction")
    if p[1] <= 0:
        return _rv(None, f, {"net_worth": p[1]}, _lbl(t, 0), [], "fraction", "net worth not positive; ROE not meaningful")
    return _rv(p[0] / p[1], f, {"pat": p[0], "equity_base": p[1], "basis": _basis(pat, denom)}, _lbl(t, 0), [], "fraction", note)


def roce(t: Table) -> RatioValue:
    f = "(pbt + finance_costs) / capital_employed; capital_employed = total_assets - current_liabilities, else net_worth + total_borrowings"
    ebit = _ebit(t, 0)
    ta, cl = t.get("total_assets", 0), t.get("current_liabilities", 0)
    ce = combine([(1, ta), (-1, cl)]) if ta is not None and cl is not None else combine([(1, t.get("net_worth", 0)), (1, t.get("total_borrowings", 0))])
    miss = []
    if ebit is None:
        miss += [m for m in ("pbt", "finance_costs") if t.get(m, 0) is None]
    if ce is None:
        miss += ["current_liabilities or (net_worth and total_borrowings)"] if ta is not None else ["net_worth", "total_borrowings"] if t.get("net_worth", 0) is None or t.get("total_borrowings", 0) is None else ["capital_employed"]
    if miss:
        return _rv(None, f, {}, _lbl(t, 0), miss, "fraction")
    p = pair(ebit, ce)
    if p is None:
        return _rv(None, f, {}, _lbl(t, 0), ["incompatible units"], "fraction")
    if p[1] <= 0:
        return _rv(None, f, {"capital_employed": p[1]}, _lbl(t, 0), [], "fraction", "capital employed not positive")
    return _rv(p[0] / p[1], f, {"ebit": p[0], "capital_employed": p[1], "basis": _basis(ebit, ce)}, _lbl(t, 0), [], "fraction")


def debt_to_equity(t: Table) -> RatioValue:
    f = "total_borrowings / net_worth"
    d, e = t.get("total_borrowings", 0), t.get("net_worth", 0)
    miss = _missing(t, [("total_borrowings", 0), ("net_worth", 0)])
    p = pair(d, e)
    if miss or p is None:
        return _rv(None, f, {}, _lbl(t, 0), miss or ["incompatible units"], "x")
    if p[1] <= 0:
        return _rv(None, f, {"net_worth": p[1]}, _lbl(t, 0), [], "x", "net worth not positive; D/E not meaningful")
    return _rv(p[0] / p[1], f, {"total_borrowings": p[0], "net_worth": p[1], "basis": _basis(d, e)}, _lbl(t, 0), [], "x")


def interest_cover(t: Table) -> RatioValue:
    f = "(pbt + finance_costs) / finance_costs"
    ebit, fc = _ebit(t, 0), t.get("finance_costs", 0)
    miss = _missing(t, [("pbt", 0), ("finance_costs", 0)])
    p = pair(ebit, fc)
    if miss or p is None:
        return _rv(None, f, {}, _lbl(t, 0), miss or ["incompatible units"], "x")
    if p[1] <= 0:
        return _rv(None, f, {"finance_costs": p[1]}, _lbl(t, 0), [], "x", "no positive finance cost; cover not defined")
    return _rv(p[0] / p[1], f, {"ebit": p[0], "finance_costs": p[1], "basis": _basis(ebit, fc)}, _lbl(t, 0), [], "x")


# ------------------------------------------------------------------------------ working capital
def _days_at(t: Table, num_item: str, den: str, i: int) -> tuple[float | None, dict[str, Any]]:
    n = t.get(num_item, i)
    d = t.revenue(i)[0] if den == "revenue" else t.get(den, i)
    p = pair(n, d)
    if p is None or p[1] <= 0:
        return None, {}
    return p[0] / p[1] * DAYS, {num_item: p[0], den: p[1]}


def days(t: Table, num_item: str, den: str, name: str) -> RatioValue:
    f = f"{num_item} / {den} * {int(DAYS)}  (closing balance, annual periods)"
    v, inp = _days_at(t, num_item, den, 0)
    miss = _missing(t, [(num_item, 0), (den if den != "revenue" else "revenue", 0)])
    series = {t.periods[i].label: _days_at(t, num_item, den, i)[0] for i in range(len(t.periods))}
    if v is None:
        return _rv(None, f, {"series": series}, _lbl(t, 0), miss or ["incompatible units or non-positive denominator"], "days")
    return _rv(v, f, {**inp, "series": series}, _lbl(t, 0), [], "days")


def _change(series: dict[str, float | None], labels: list[str]) -> tuple[float | None, str | None, str | None]:
    vals = [(l, series.get(l)) for l in labels if series.get(l) is not None]
    if len(vals) < 2:
        return None, None, None
    return vals[0][1], vals[-1][1], f"{vals[-1][0]}->{vals[0][0]}"   # latest, oldest, span


def days_change(t: Table, num_item: str, den: str, name: str) -> RatioValue:
    f = f"({name}[latest] - {name}[oldest]) / {name}[oldest]"
    labels = [p.label for p in t.periods]
    series = {labels[i]: _days_at(t, num_item, den, i)[0] for i in range(len(labels))}
    new, old, span = _change(series, labels)
    if new is None or old is None:
        return _rv(None, f, {"series": series}, _lbl(t, 0), [f"{name}: need >=2 annual periods with {num_item} and {den}"], "fraction")
    if old <= 0:
        return _rv(None, f, {"series": series}, span, [], "fraction", "oldest base not positive")
    return _rv(new / old - 1, f, {"latest": new, "oldest": old, "series": series}, span, [], "fraction")


def working_capital_trend(t: Table) -> RatioValue:
    f = "cash_conversion_cycle[latest] - cash_conversion_cycle[oldest]; ccc = receivable_days + inventory_days - payable_days"
    labels = [p.label for p in t.periods]
    series: dict[str, float | None] = {}
    for i, l in enumerate(labels):
        r, inv, pay = (_days_at(t, "trade_receivables", "revenue", i)[0], _days_at(t, "inventories", "cost_of_materials", i)[0],
                       _days_at(t, "trade_payables", "cost_of_materials", i)[0])
        series[l] = None if None in (r, inv, pay) else r + inv - pay
    new, old, span = _change(series, labels)
    if new is None or old is None:
        return _rv(None, f, {"series": series}, _lbl(t, 0), ["trade_receivables, inventories, trade_payables, cost_of_materials over >=2 periods"], "days")
    return _rv(new - old, f, {"latest_ccc": new, "oldest_ccc": old, "series": series}, span, [], "days", "positive = cycle lengthening")


def asset_turnover(t: Table) -> RatioValue:
    f = "revenue / average(total_assets[latest], total_assets[prior])  (closing if prior unavailable)"
    rev, rb = t.revenue(0)
    a0, a1 = t.get("total_assets", 0), t.get("total_assets", 1)
    miss = (["revenue"] if rev is None else []) + (["total_assets"] if a0 is None else [])
    if miss:
        return _rv(None, f, {}, _lbl(t, 0), miss, "x")
    avg = combine([(1, a0), (1, a1)]) if a1 is not None else None
    base = Amt(avg.raw / 2, avg.unit_key, None if avg.cr is None else avg.cr / 2) if avg is not None else a0
    p = pair(rev, base)
    if p is None or p[1] <= 0:
        return _rv(None, f, {}, _lbl(t, 0), ["incompatible units or non-positive assets"], "x")
    return _rv(p[0] / p[1], f, {"revenue": p[0], "asset_base": p[1], "revenue_basis": rb}, _lbl(t, 0), [], "x",
               None if avg is not None else "closing total assets used")


# ------------------------------------------------------------------------------ cash conversion
def cash_conversion(t: Table, denom: str, n_years: int, name: str) -> RatioValue:
    f = f"sum(cfo) / sum({denom}) over latest {n_years} annual period(s)"
    miss, cs, ds = [], [], []
    for i in range(n_years):
        c, d = t.get("cfo", i), t.get(denom, i)
        if c is None:
            miss.append("cfo" if i == 0 else f"cfo[prev{i}]")
        if d is None:
            miss.append(denom if i == 0 else f"{denom}[prev{i}]")
        p = pair(c, d)
        if c is not None and d is not None:
            if p is None:
                return _rv(None, f, {}, _lbl(t, 0), ["incompatible units"], "x")
            cs.append(p[0]); ds.append(p[1])
    if miss:
        return _rv(None, f, {}, _lbl(t, 0), miss, "x")
    if sum(ds) <= 0:
        return _rv(None, f, {"cfo": cs, denom: ds}, _lbl(t, 0), [], "x", f"{denom} not positive; ratio not meaningful")
    return _rv(sum(cs) / sum(ds), f, {"cfo": cs, denom: ds, "n_years": n_years}, f"{_lbl(t, n_years - 1)}->{_lbl(t, 0)}", [], "x")


# ------------------------------------------------------------------------------ entry point
def compute_ratios(lines: Sequence[FinancialLineLike]) -> dict[str, RatioValue]:
    """All ratios for one issuer. Every entry is returned; unavailable ones carry value=None and `missing`."""
    t = Table(lines)
    return {
        "revenue_growth_yoy": growth_yoy(t, "revenue"),
        "revenue_cagr": cagr(t, "revenue"),
        "pat_growth_yoy": growth_yoy(t, "pat"),
        "pat_cagr": cagr(t, "pat"),
        "ebitda_growth_yoy": growth_yoy(t, "ebitda"),
        "ebitda_margin": margin(t, "ebitda", "ebitda_margin"),
        "pbt_margin": margin(t, "pbt", "pbt_margin"),
        "pat_margin": margin(t, "pat", "pat_margin"),
        "roe": roe(t),
        "roce": roce(t),
        "debt_to_equity": debt_to_equity(t),
        "interest_cover": interest_cover(t),
        "receivable_days": days(t, "trade_receivables", "revenue", "receivable_days"),
        "inventory_days": days(t, "inventories", "cost_of_materials", "inventory_days"),
        "payable_days": days(t, "trade_payables", "cost_of_materials", "payable_days"),
        "receivable_days_change": days_change(t, "trade_receivables", "revenue", "receivable_days"),
        "working_capital_trend": working_capital_trend(t),
        "asset_turnover": asset_turnover(t),
        "cfo_to_ebitda": cash_conversion(t, "ebitda", 1, "cfo_to_ebitda"),
        "cfo_to_pat": cash_conversion(t, "pat", 1, "cfo_to_pat"),
        "cfo_to_ebitda_3y": cash_conversion(t, "ebitda", 3, "cfo_to_ebitda_3y"),
        "cfo_to_pat_3y": cash_conversion(t, "pat", 3, "cfo_to_pat_3y"),
    }
