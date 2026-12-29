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
from datetime import date, timedelta

_MONTHS = {"three": 3, "six": 6, "nine": 9, "twelve": 12}
_MON = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_MON_NO = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
# 'June 30, 2026', 'March 31,2026', '31st March 2026', '31 March 2026'
# '31.03.2026', '30-06-2026', '31/03/2026' (day first, as printed in Indian filings)
_NUMDATE = r"\b(?P<d3>\d{1,2})(?P<sep>[./-])(?P<m3>0?[1-9]|1[0-2])(?P=sep)(?P<y3>(?:19|20)\d\d)\b"
_DATE = (rf"(?:\b(?P<m1>{_MON})\.?\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(?P<y1>\d{{4}})\b"
         rf"|\b(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m2>{_MON})\.?\s*,?\s*(?P<y2>\d{{4}})\b"
         rf"|{_NUMDATE})")
_KEY = (r"(?:(?:for\s+the\s+)?(?P<cnt>three|six|nine|twelve)\s+months?\s+(?:period\s+)?ended"
        r"|(?:for\s+the\s+)?(?P<yr12>(?:fiscal\s+year|fiscal|financial\s+year|year)\s+ended"
        r"|(?:fiscal\s+year|fiscal|fy)(?=\s*(?:19|20)\d\d\b))"          # 'Fiscal 2026' / 'FY2026' column headers
        r"|(?:for\s+the\s+)?(?P<stub>period)\s+ended"
        r"|(?P<asat>as\s+(?:at|on)))")
_TOKEN = re.compile(rf"(?P<key>{_KEY})|(?P<date>{_DATE})|\b(?P<yr>(?:19|20)\d\d)\b", re.I)
_PERIOD = re.compile(rf"{_KEY}|{_DATE}", re.I)           # does a header exist on this page?
_NUM = re.compile(r"^\(?-?[\d,]+(?:\.\d+)?\)?$")
_DASH = re.compile(r"^[-\u2013\u2014]$")
_AMOUNT = re.compile(r"^\(?-?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\)?$|^\(?-?\d+\.\d+\)?$")
_UNIT_WORD = r"(million|lakhs?|lacs?|crores?|billion|thousands?)"
# '(₹ in Lakhs)', '(in ₹ million, ...)', '(Amount in ₹ million, unless ...)', '(Rs. in lakhs)'
_UNIT = re.compile(rf"in\s+(?:₹|rs\.?|inr)\s*{_UNIT_WORD}|(?:₹|rs\.?|inr)\s*in\s+{_UNIT_WORD}", re.I)
# 'recognised in Statement of Profit and Loss' in a note's row label is a mention, not the table's heading
_MENTION = re.compile(r"\b(?:in|to|under|from)\s+(?:the\s+)?(?:restated\s+)?(?:consolidated\s+|standalone\s+)?$", re.I)
# the page says its columns are periods ('For the period/year ended'), even if printed away from the dates
_ENDED = re.compile(r"\b(?:year|period)(?:\s*/\s*(?:year|period))?\s+ended\b", re.I)
_TITLE = re.compile(r"statement\s+of\s+(profit\s*(?:and|&)\s*loss|assets\s*(?:and|&)\s*liabilities|cash\s*flows?)|(balance\s+sheet)", re.I)
# printed table markers that are not part of the label: '(C)', '(A)+(B)', '(G)=(E)-(F)', '(C = A+B)'
_MARK = re.compile(r"(?:\s*[=+\-]?\s*\((?:[A-Za-z](?:\s*[-+=]\s*[A-Za-z])*)\))+\s*$")
_ENUM = re.compile(r"^\(?(?:[ivx]{1,4}|[a-z])\)\s*", re.I)
# serial numbers printed before a row label: 'I. Revenue from Operations', 'XI. Profit (after tax) for the Year', 'V.Total expenses'
_SERIAL = re.compile(r"^(?:[IVX]{1,5}|[ivx]{1,5})\s*\.\s*(?=[A-Za-z(])")
# the taxonomy would read these as a total; they are components or intermediate subtotals
_NOT_TOTAL = {
    "tax": re.compile(r"^(current|deferred|adjustment)|provision for tax", re.I),
    "pbt": re.compile(r"share of|associate|joint venture|before\s*\(?\s*extra-?ordinary", re.I),   # intermediate subtotals
    "total_borrowings": None,           # handled below: a bare 'Borrowings' is only the non-current OR current half
}
_TOTALISH = re.compile(r"\b(total|debt|gross)\b|long term and short term", re.I)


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


def _mk_date(m: re.Match) -> date | None:
    try:
        if m.groupdict().get("m1"):
            return date(int(m.group("y1")), _MON_NO[m.group("m1")[:3].lower()], int(m.group("d1")))
        if m.group("d3"):
            return date(int(m.group("y3")), int(m.group("m3")), int(m.group("d3")))
        return date(int(m.group("y2")), _MON_NO[m.group("m2")[:3].lower()], int(m.group("d2")))
    except (ValueError, KeyError):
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


_FY_DEF = re.compile(rf"(?:ending\s+on|financial\s+year\s+ends?\s+on|12-month\s+period\s+ended)\s+(?P<m>{_MON})\.?\s+(?P<d>\d{{1,2}})\s+of\s+(?:that\s+particular|every|each|the\s+relevant)", re.I)


def fiscal_year_end_from_text(pages: list[str]) -> tuple[int, int] | None:
    """(month, day) of the fiscal year-end when the document itself defines it ('Fiscal ... ending on March 31 of that
    particular calendar year'); None if absent or if the definitions disagree."""
    found: set[tuple[int, int]] = set()
    for t in pages:
        for m in _FY_DEF.finditer(re.sub(r"\s+", " ", t)):
            found.add((_MON_NO[m.group("m")[:3].lower()], int(m.group("d"))))
    return next(iter(found)) if len(found) == 1 else None


def _stub_months(end: date, fy: tuple[int, int] | None) -> int | None:
    """Months from the latest fiscal year-end before `end` to `end`; only for a month-end `end`, result 1..11."""
    if fy is None or end is None or (end + timedelta(days=1)).day != 1:
        return None
    fm, fd = fy
    prev_year = end.year if (end.month, end.day) > (fm, fd) else end.year - 1
    n = (end.year - prev_year) * 12 + end.month - fm
    return n if 1 <= n <= 11 else None


def _periods(hdr: str, fy_end: tuple[int, int] | None = None,
             infer_stub: bool = True) -> list[tuple[str, date | None, int | None]]:
    """Ordered (label, period_end, months) columns from the header text. A keyword ('Year ended', 'As at', 'Three
    months period ended') applies to every date / bare year that follows until the next keyword, so
    'For the Year Ended 31st March 2026 31st March 2025 31st March 2024' and 'As at 2026 2025 2024' both give 3 columns."""
    out: list[tuple[str, date | None, int | None, str]] = []
    queue: list[tuple[str, int | None, str]] = []      # keywords seen but not yet paired with a date
    cur = None                                          # keyword that governs further dates / bare years
    chain = False
    for m in _TOKEN.finditer(hdr):
        if m.group("key"):
            if m.group("cnt"):
                k = (re.sub(r"\s+", " ", m.group("key")).strip(), _MONTHS[m.group("cnt").lower()], "cnt")
            elif m.group("yr12"):
                k = (re.sub(r"\s+", " ", m.group("key")).strip(), 12, "yr")
            elif m.group("stub"):
                k = (re.sub(r"\s+", " ", m.group("key")).strip(), None, "stub")
            else:
                k = (re.sub(r"\s+", " ", m.group("key")).strip(), None, "asat")
            queue.append(k)
            cur, chain = k, True
        elif m.group("date") and cur:
            # stacked headers ('Period ended / Year ended / Year ended ... 30 June 2026 / 31 March 2026 ...') list all
            # keywords first and all dates after: pair them in order; extra dates inherit the last keyword
            k = queue.pop(0) if queue else cur
            out.append((f"{k[0]} {re.sub(chr(32) + '+', ' ', m.group('date'))}", _mk_date(m), k[1], k[2]))
            chain = False
        elif m.group("yr") and cur and chain:
            k = queue.pop(0) if queue else cur
            out.append((f"{k[0]} {m.group('yr')}", None, k[1], k[2]))
    res = []
    dated = {(x[1].month, x[1].day) for x in out if x[3] == "yr" and x[1] is not None}
    fy = next(iter(dated)) if len(dated) == 1 else fy_end      # fiscal year-end shared by the annual columns, else the document's definition
    for i, (lab, d, mo, kind) in enumerate(out):
        if kind == "stub" and d is not None:       # 'Period ended June 30, 2026' next to 'Year ended March 31, 2026'
            nxt = next((x for x in out[i + 1:] if x[3] == "yr" and x[1] is not None), None)
            if nxt is not None and 60 <= (d - nxt[1]).days <= 300:
                mo = round((d - nxt[1]).days / 30.44)
            elif mo is None and infer_stub:                        # no dated annual column ('Fiscal 2026'): use the shared / defined year-end
                mo = _stub_months(d, fy)
        res.append((lab, d, mo))
    return res


def _bare_date_periods(hdr: str, stock: bool, page: str,
                       fy_end: tuple[int, int] | None) -> list[tuple[str, date | None, int | None]]:
    """Columns headed by numeric dates alone ('30.06.2026  31.03.2026  31.03.2025'), with 'As at' / 'For the
    period/year ended' printed elsewhere on the page. A flow column gets a length only if the page says 'ended':
    12 months for the fiscal year-end shared by the columns (or defined by the document), else the stub length."""
    runs: list[list[re.Match]] = []
    for m in re.finditer(_NUMDATE, hdr):
        if runs and not hdr[runs[-1][-1].end():m.start()].strip():
            runs[-1].append(m)
        else:
            runs.append([m])
    run = max(runs, key=len, default=[])
    ds = [_mk_date(m) for m in run]
    if len(run) < 2 or None in ds or ds not in (sorted(set(ds)), sorted(set(ds), reverse=True)):
        return []
    if stock:
        return [(f"As at {m.group(0)}", d, None) for m, d in zip(run, ds)]
    if not _ENDED.search(page):
        return [(m.group(0), d, None) for m, d in zip(run, ds)]
    md = [(d.month, d.day) for d in ds]
    shared = {x for x in md if md.count(x) > 1}
    fy = next(iter(shared)) if len(shared) == 1 else fy_end
    return [(f"Year ended {m.group(0)}", d, 12) if (d.month, d.day) == fy
            else (f"Period ended {m.group(0)}", d, _stub_months(d, fy)) for m, d in zip(run, ds)]


def _clean(label: str) -> str:
    s = re.sub(r"\s+", " ", label).strip()
    s = _SERIAL.sub("", _ENUM.sub("", s))
    prev = None
    while prev != s:
        prev, s = s, _MARK.sub("", s).strip()
    return s.strip(" :")


def _split_numeric(lines: list[str]) -> list[str]:
    out: list[str] = []
    for ln in lines:
        toks = ln.split()
        if len(toks) > 1 and all(_NUM.match(t) or _DASH.match(t) for t in toks):
            out.extend(toks)
        else:
            out.append(ln)
    return out


def parse_page(text: str, page_no: int, canon, statement_of=None, inherited=None, require_restated: bool = False,
               fy_end: tuple[int, int] | None = None):
    """canon: label -> canonical item or None; statement_of: item -> 'pl'|'bs'|'cf'|... (items are emitted only
    on their own statement, so cash-flow working-capital *movements* are never read as balances).
    inherited: (statement, unit, periods, consolidated) of the previous page, for continuation pages (a title-less
    page that repeats the column header, or one that directly follows a page that had one).
    Returns (hits, state for the next page)."""
    lines = _split_numeric([re.sub(r"\s+", " ", ln).strip() for ln in text.split("\n")])
    lines = [x for x in lines if x]
    head = " ".join(lines[:80])
    cut = next((k for k, x in enumerate(lines[:80]) if _AMOUNT.match(x)), 80)
    title = next((m for m in _TITLE.finditer(head) if not _MENTION.search(head[:m.start()])), None)
    if not title:
        # PDF text order can put the statement's heading AFTER its rows (the heading is a separate text block laid out
        # last): accept a short heading-like line anywhere on the page, so the page is not read as a continuation of the
        # previous statement (e.g. a P&L page that follows the balance sheet)
        for x in lines[80:]:
            if len(x.split()) <= 16 and not any(_NUM.match(t) for t in x.split()) and _TITLE.search(x) \
                    and not _MENTION.search(x[:_TITLE.search(x).start()]):
                title = _TITLE.search(x)
                head = head + " " + x
                break
    t_end = 0                                       # column headers start after the title line(s): a title such as
    if title:                                       # '... PROFIT & LOSS FOR THE PERIOD ENDED 30TH JUNE 2026' is not a column
        t_end = next((k + 1 for k in range(min(cut, 12)) if _TITLE.search(" ".join(lines[:k + 1]))), 0)
    hdr = " ".join(lines[t_end:cut])
    periods = _periods(hdr, fy_end) if _PERIOD.search(hdr) else []
    page = " ".join(lines)

    def columns(stock: bool):
        if stock:                              # balance-sheet columns are 'as at' points: no flow length to infer
            return _periods(hdr, fy_end, infer_stub=False) or _bare_date_periods(hdr, True, page, fy_end)
        return periods or _bare_date_periods(hdr, False, page, fy_end)

    if title:
        if require_restated and "restated" not in head.lower():
            return [], None
        word = (title.group(1) or title.group(2)).lower()
        statement = "bs" if word.startswith(("assets", "balance")) else "pl" if re.match(r"profit", word) else "cf"
        mu = _UNIT.search(head)
        unit = (mu.group(1) or mu.group(2)).lower().rstrip("s") if mu else "unknown"
        consolidated = True if "consolidated" in head.lower() else None
        periods = columns(statement == "bs")
        fresh = bool(periods)
    elif inherited:
        statement, unit, iperiods, consolidated, ifresh = inherited
        periods = columns(statement == "bs")
        if not periods:
            if not ifresh:
                return [], None
            periods = iperiods                     # header-less continuation of the previous page's table
        fresh = bool(_PERIOD.search(hdr))
    else:
        return [], None
    n = len(periods)
    if n < 2:
        return [], None
    out: list[VHit] = []
    seen: set[str] = set()
    i = 0
    while i < len(lines):
        if _NUM.match(lines[i]) or _DASH.match(lines[i]):
            i += 1
            continue
        hit = None
        for span in (1, 2, 3):            # labels wrapped over up to three lines
            if i + span > len(lines) or any(_NUM.match(x) or _DASH.match(x) for x in lines[i:i + span]):
                break
            if span > 1 and any(canon(_clean(x)) for x in lines[i + 1:i + span]):
                break                     # the next line is a row of its own, not the wrapped tail of this label
            label = " ".join(lines[i:i + span])
            item = canon(_clean(label))
            if item and statement_of is not None and statement_of(item) != statement:
                item = None
            if item and item in _NOT_TOTAL and _NOT_TOTAL[item] is not None and _NOT_TOTAL[item].search(_clean(label)):
                item = None
            if item == "total_borrowings" and not _TOTALISH.search(_clean(label)):
                item = None
            if not item or item in seen:
                continue
            vals, raw, j = [], [], i + span
            while j < len(lines) and len(raw) < n + 1 and (_NUM.match(lines[j]) or _DASH.match(lines[j])):
                raw.append(lines[j])
                j += 1
            if len(raw) == n + 1 and re.fullmatch(r"\d{1,3}", raw[0]):
                vals = [_value(t) for t in raw[1:]]          # leading 'Note' reference column, printed before the values
            elif len(raw) == n:
                vals = [_value(t) for t in raw]
            else:
                vals = []
            if len(vals) == n and all(v is not None for v in vals):
                hit = (label, item, vals, raw, j)
                break
        if hit is None:
            i += 1
            continue
        label, item, vals, raw, j = hit
        quote = " ".join([label] + raw)
        for k, ((plabel, pend, months), v) in enumerate(zip(periods, vals)):
            out.append(VHit(_clean(label), statement, v, unit, page_no, quote, plabel, pend, k, months, consolidated,
                            0.6 if unit != "unknown" else 0.45))
        seen.add(item)
        i = j
    return out, (statement, unit, periods, consolidated, fresh)


def extract(pages: list[str], page_range: tuple[int, int], canon, statement_of=None,
            require_restated: bool = False) -> list[VHit]:
    """require_restated: only read titled statements that say 'restated' (used for the whole-document scan)."""
    a, b = page_range
    hits: list[VHit] = []
    carry = None
    seen_items: set[tuple[str, str]] = set()
    fy_end = fiscal_year_end_from_text(pages)
    for pg in range(max(1, a), min(len(pages), b) + 1):
        hs, carry = parse_page(pages[pg - 1], pg, canon, statement_of, carry, require_restated, fy_end)
        for h in hs:                      # first table wins per (statement, item)
            key = (h.statement, canon(h.line_item))
            if key in seen_items and h.period_index == 0:
                hs = [x for x in hs if canon(x.line_item) != key[1]]
        for h in hs:
            seen_items.add((h.statement, canon(h.line_item)))
        hits.extend(hs)
    return hits
