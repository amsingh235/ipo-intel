"""Deterministic (regex) extraction of offer terms from DRHP/RHP/prospectus page texts.

Pure functions over a list of page texts: no DB, no network, no LLM. Every hit carries the page it came from and a
verbatim-ish quote; service.extract_offer_terms() verifies each quote against the stored pages before it is allowed
to become data_class 'official'. A term that is a placeholder ([●]) or ambiguous is simply not emitted.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .textutil import collapse_ws, parse_number, to_crore, unit_label
from .types import SectionSpan

_CUR = r"(?:(?:₹|Rs\.?|INR|`)\s*|[%&=]\s*)?"
_NUM = r"(\d[\d,]*(?:\.\d+)?)"
_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
     "december"], 1)}
_MON = r"(January|February|March|April|May|June|July|August|September|October|November|December)"
_DATE = (rf"(?:{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(\d{{4}})|(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MON}\s*,?\s*(\d{{4}}))")
_WEEKDAY = r"(?:(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,?\s*)?"
_UNIT = r"(million|millions|crore|crores|lakh|lakhs|lac|lacs|billion|mn)"


@dataclass
class TermHit:
    field: str
    value: Any
    page: int
    quote: str
    unit: str | None = None
    confidence: float = 0.8
    note: str | None = None


def _clean_page(t: str) -> str:
    t = re.sub(r"\|(?:None)?", " ", t)
    t = re.sub(r"\(cid:\d+\)", " ", t)
    return collapse_ws(t)


def _quote(text: str, start: int, end: int, pre: int = 60, post: int = 80) -> str:
    a, b = max(0, start - pre), min(len(text), end + post)
    while a > 0 and a < start and text[a - 1] != " ":
        a += 1
    while b < len(text) and b > end and text[b] != " ":
        b -= 1
    return text[a:b].strip()


def _to_date(m: re.Match[str], off: int) -> date | None:
    g = m.groups()[off:off + 6]
    try:
        if g[0]:
            return date(int(g[2]), _MONTHS[g[0].lower()], int(g[1]))
        return date(int(g[5]), _MONTHS[g[4].lower()], int(g[3]))
    except (ValueError, TypeError, KeyError):
        return None


def detect_document_kind(pages: list[str]) -> tuple[str | None, int, str]:
    for i, t in enumerate(pages[:3]):
        up = collapse_ws(t).upper()
        for pat, kind in ((r"DRAFT RED HERRING PROSPECTUS", "DRHP"), (r"RED HERRING PROSPECTUS", "RHP"),
                          (r"\bPROSPECTUS\b", "prospectus")):
            m = re.search(pat, up)
            if m:
                return kind, i + 1, collapse_ws(t)[max(0, m.start() - 10): m.end() + 40].strip()
    return None, 1, ""


# --------------------------------------------------------------------------------------------- scalar terms
_PB = re.compile(
    rf"PRICE\s*BAND\s*(?:IS|OF|:|–|-|FOR\s+THE\s+\w+)*\s*(?:BETWEEN\s+)?{_CUR}{_NUM}\s*(?:/-|/)?\s*(?:PER\s+EQUITY\s+SHARE)?\s*"
    rf"(?:TO|AND|-|–)\s*{_CUR}{_NUM}", re.I)
_FLOOR_CAP = re.compile(
    rf"FLOOR\s+PRICE\s*(?:OF|IS|:)?\s*{_CUR}{_NUM}\s*(?:/-)?\s*(?:PER\s+EQUITY\s+SHARE)?\s*(?:AND|,|&)\s*(?:THE\s+)?CAP\s+PRICE\s*(?:OF|IS|:)?\s*{_CUR}{_NUM}", re.I)
_FLOOR_TO_CAP = re.compile(
    rf"FLOOR\s+PRICE\s*(?:OF|IS|:)?\s*{_CUR}{_NUM}\s*(?:/-)?\s*(?:PER\s+EQUITY\s+SHARE)?\s*(?:TO|AND|,|&)\s*(?:THE\s+)?CAP\s+PRICE\s*(?:OF|IS|:)?\s*{_CUR}{_NUM}", re.I)
_MIN_MAX = re.compile(
    rf"MINIMUM\s+PRICE\s*(?:\(\s*(?:I\.E\.,?\s*)?(?:THE\s+)?FLOOR\s+PRICE\s*\))?\s*(?:OF|IS)?\s*{_CUR}{_NUM}\s*(?:/-)?\s*(?:PER\s+EQUITY\s+SHARE)?\s*(?:\(\s*(?:I\.E\.,?\s*)?(?:THE\s+)?FLOOR\s+PRICE\s*\))?\s*AND\s+(?:THE\s+)?MAXIMUM\s+PRICE\s*(?:\([^)]*\))?\s*(?:OF|IS)?\s*{_CUR}{_NUM}", re.I)
_FV = re.compile(
    rf"FACE\s*VALUE\s*(?:OF\s+(?:THE\s+)?(?:OUR\s+)?(?:EQUITY\s+)?SHARES?\s+)?(?:IS|OF|:|=)?\s*(?:RE\.?\s*|RS\.?\s*)?{_CUR}(\d+(?:\.\d+)?)\s*(?:/-)?\s*(?:EACH|PER)", re.I)
_LOT_MIN = re.compile(
    rf"BIDS?\s+CAN\s+BE\s+MADE\s+FOR\s+A\s+MINIMUM\s+OF\s+{_NUM}\s+EQUITY\s+SHARES?\s+AND\s+IN\s+MULTIPLES\s+OF\s+{_NUM}", re.I)
_LOT_A = re.compile(rf"(?:MINIMUM\s+BID\s+LOT|BID\s+LOT(?:\s+SIZE)?|MARKET\s+LOT|LOT\s+SIZE)[\s\W]{{0,6}}(?:IS|OF|ARE)?[\s\W]{{0,6}}{_NUM}\s*(?:\(\w+\)\s*)?(?:EQUITY\s+)?SHARES?", re.I)


_EXAMPLE = re.compile(r"FOR\s+(?:INSTANCE|EXAMPLE)|ASSUM|ILLUSTRAT|HYPOTHETIC|SUPPOSE|ILLUSTRATIVE|E\.G\.", re.I)


def _mode_hit(hits: list[tuple[Any, int, str]]) -> tuple[Any, int, str, int] | None:
    if not hits:
        return None
    cnt = Counter(h[0] for h in hits)
    best = max(cnt.values())
    for v, p, q in hits:          # first occurrence (document order) among the most frequent values
        if cnt[v] == best:
            return v, p, q, best
    return None


def _scan_pages(pages: list[str], first: int, last: int) -> list[tuple[int, str]]:
    return [(i + 1, _clean_page(pages[i])) for i in range(max(0, first - 1), min(len(pages), last))]


def _price_band(clean: list[tuple[int, str]]) -> list[TermHit]:
    hits: list[tuple[Any, int, str]] = []
    for pg, t in clean:
        for pat in (_PB, _FLOOR_CAP, _FLOOR_TO_CAP, _MIN_MAX):
            for m in pat.finditer(t):
                lo, hi = parse_number(m.group(1)), parse_number(m.group(2))
                if lo and hi and 0 < lo <= hi <= lo * 1.5 and hi < 1e6:
                    if _EXAMPLE.search(t[max(0, m.start() - 70): m.start() + 12]):
                        continue            # 'for instance, assume a price band of ...' is not the band
                    hits.append(((lo, hi), pg, _quote(t, m.start(), m.end())))
    best = _mode_hit(hits)
    if not best:
        return []
    (lo, hi), pg, q, n = best
    return [TermHit("price_band", {"low": lo, "high": hi}, pg, q, "INR", 0.9 if n > 1 else 0.8)]


def _face_value(clean: list[tuple[int, str]]) -> list[TermHit]:
    hits = []
    for pg, t in clean:
        for m in _FV.finditer(t):
            v = parse_number(m.group(1))
            if v and 0 < v <= 1000:
                hits.append((v, pg, _quote(t, m.start(), m.end())))
    best = _mode_hit(hits)
    return [TermHit("face_value", best[0], best[1], best[2], "INR", 0.9 if best[3] > 1 else 0.75)] if best else []


def _lot_size(clean: list[tuple[int, str]]) -> list[TermHit]:
    hits = []
    for pg, t in clean:
        for m in _LOT_MIN.finditer(t):
            a, b = parse_number(m.group(1)), parse_number(m.group(2))
            if a and b and a == int(a) and b == int(b):
                hits.append((int(b), pg, _quote(t, m.start(), m.end())))
        for m in _LOT_A.finditer(t):
            v = parse_number(m.group(1))
            if v and v == int(v) and 1 <= v <= 50000 and not re.search(r"\bBY\s+THE\s+$", t[max(0, m.start() - 8): m.start()], re.I):
                hits.append((int(v), pg, _quote(t, m.start(), m.end())))
    best = _mode_hit(hits)
    return [TermHit("lot_size", best[0], best[1], best[2], "shares", 0.9 if best[3] > 1 else 0.75)] if best else []


# --------------------------------------------------------------------------------------------- issue size
_AMT_AFTER = re.compile(rf"(?:AGGREGATING|AMOUNTING|AGGREGATE\s+AMOUNT|FOR\s+AN\s+AMOUNT)\s*(?:UP\s*TO|OF|TO)?\s*(?:UP\s*TO)?\s*{_CUR}{_NUM}\s*{_UNIT}\b", re.I)
_AMT_DIRECT = re.compile(rf"^\s*(?:OF\s+)?(?:UP\s*TO\s*|UPTO\s*)?{_CUR}{_NUM}\s*{_UNIT}\b", re.I)
_SHARES_DIRECT = re.compile(rf"^\s*(?:OF\s+)?(?:UP\s*TO\s*|UPTO\s*)?{_NUM}\s*EQUITY\s+SHARES?", re.I)
_SIZE_STOP = re.compile(r"FRESH\s+ISSUE|OFFER\s+FOR\s+SALE|\bBY\s+(?:THE\s+)?SELLING|\bBY\s+THE\s+PROMOTER|COMPRISING|CONSISTING", re.I)


def _issue_size(clean: list[tuple[int, str]]) -> list[TermHit]:
    """Fresh issue / OFS sizes. Candidates inside the 'comprising a Fresh Issue ... and an Offer for Sale ...' sentence
    (priority 0) beat table cells and other mentions (priority 1); ties go to the earliest page."""
    out: list[TermHit] = []
    for fld, anchor in (("fresh_issue", r"FRESH\s+ISSUE"), ("ofs", r"OFFER\s+FOR\s+SALE")):
        best: dict[str, tuple[int, int, TermHit]] = {}
        for pg, t in clean:
            for m in re.finditer(anchor, t, re.I):
                w = t[m.end(): m.end() + 300]
                if re.match(r"[\u201d\"')]", w):
                    continue                                    # '(the "Fresh Issue")' is a definition, not a size
                if fld == "ofs" and re.search(r"(?:FRESH\s+ISSUE|FRESH\s+OFFER)\s*(?:AND|&|/|,)\s*$", t[max(0, m.start() - 24): m.start()], re.I):
                    continue                                    # combined 'Fresh Issue and Offer for Sale' amount
                if fld == "fresh_issue" and re.match(r"\s*(?:AND|&|/)\s*(?:AN\s+)?OFFER\s+FOR\s+SALE", w, re.I):
                    continue
                if re.search(r"NOT\s+APPLICABLE|NIL|N\.?A\.?\s*$", t[max(0, m.start() - 30): m.start()] + w[:25], re.I):
                    continue
                prio = 0 if re.search(r"COMPRIS|CONSIST|OF\s+WHICH|PUBLIC\s+(?:OFFER|ISSUE)", t[max(0, m.start() - 160): m.start()], re.I) else 1
                stop = _SIZE_STOP.search(w, 3)
                wn = w[: stop.start()] if stop and stop.start() > 3 else w
                ms = _SHARES_DIRECT.search(wn)
                if ms:
                    v = parse_number(ms.group(1))
                    if v and v == int(v) and v >= 100:
                        h = TermHit(f"{fld}_shares", int(v), pg, _quote(t, m.start(), m.end() + ms.end(), 30, 40), "shares", 0.8)
                        if f"{fld}_shares" not in best or (prio, pg) < best[f"{fld}_shares"][:2]:
                            best[f"{fld}_shares"] = (prio, pg, h)
                for pat in (_AMT_DIRECT, _AMT_AFTER):
                    ma = pat.search(w if pat is _AMT_AFTER and not stop else (wn if pat is _AMT_DIRECT else w[: stop.start()] if stop else w))
                    if ma:
                        v = parse_number(ma.group(1))
                        cr = to_crore(v, unit_label(ma.group(2))) if v is not None else None
                        if cr is not None and cr > 0:
                            h = TermHit(f"{fld}_cr", round(cr, 4), pg, _quote(t, m.start(), m.end() + ma.end(), 30, 30), "INR crore", 0.8,
                                        f"stated as {ma.group(1)} {ma.group(2).lower()}; converted to crore")
                            if f"{fld}_cr" not in best or (prio, pg) < best[f"{fld}_cr"][:2]:
                                best[f"{fld}_cr"] = (prio, pg, h)
                            break
        out += [v[2] for v in best.values()]
    return out


def _offer_size(clean: list[tuple[int, str]]) -> list[TermHit]:
    for pg, t in clean:
        for m in re.finditer(r"(?:INITIAL\s+)?PUBLIC\s+(?:OFFER|ISSUE)\s+OF", t, re.I):
            w = t[m.end(): m.end() + 420]
            ma = _AMT_AFTER.search(w)
            if ma and not _SIZE_STOP.search(w[: ma.start()]):
                v = parse_number(ma.group(1))
                cr = to_crore(v, unit_label(ma.group(2))) if v is not None else None
                if cr:
                    return [TermHit("offer_size_cr", round(cr, 4), pg, _quote(t, m.start(), m.end() + ma.end(), 10, 20), "INR crore",
                                    0.75, f"stated as {ma.group(1)} {ma.group(2).lower()}; converted to crore")]
    return []


# --------------------------------------------------------------------------------------------- dates
_DATE_LABELS = [
    ("bid_open_date", r"(?:BID(?:DING)?\s*/?\s*)?(?:OFFER|ISSUE)\s+(?:PERIOD\s+)?(?:OPENS?|OPENED|OPENING)\s*(?:ON|DATE)?"),
    ("bid_open_date", r"BID(?:DING)?\s*/?\s*(?:OFFER|ISSUE)\s*(?:PERIOD\s*)?(?:SHALL\s+)?(?:OPENS?|COMMENCES?)\s*(?:ON)?"),
    ("bid_close_date", r"(?:BID(?:DING)?\s*/?\s*)?(?:OFFER|ISSUE)\s+(?:PERIOD\s+)?(?:CLOSES?|CLOSED|CLOSING)\s*(?:ON|DATE)?"),
    ("anchor_bid_date", r"ANCHOR\s+INVESTOR\s+(?:BIDDING|BID)\s+(?:DATE|/\s*(?:OFFER|ISSUE)\s+PERIOD)\s*(?:IS|:)?"),
]


def _dates(clean: list[tuple[int, str]]) -> list[TermHit]:
    out, seen = [], set()
    for fld, lab in _DATE_LABELS:
        if fld in seen:
            continue
        pat = re.compile(rf"{lab}\s*[:\-–]?\s*{_WEEKDAY}{_DATE}", re.I)
        for pg, t in clean:
            m = pat.search(t)
            if m:
                d = _to_date(m, 0)
                if d and 1990 < d.year < 2100:
                    out.append(TermHit(fld, d.isoformat(), pg, _quote(t, m.start(), m.end(), 10, 5), None, 0.9))
                    seen.add(fld)
                    break
    return out


# --------------------------------------------------------------------------------------------- intermediaries
_ORG = re.compile(
    r"^(?:[A-Z][A-Za-z0-9&.\-']*\s+){0,7}(?:Limited|Ltd\.?|LLP|Private Limited|Pvt\.? Ltd\.?|Advisors|Advisory|Capital|"
    r"Securities|Markets|Bank|Partners|Corporation|Services)(?:\s*\([^)]{3,60}\))?\.?$")
_NOT_ORG = re.compile(r"contact|telephone|tel\.|e-?mail|website|sebi|grievance|address|floor|road|marg|tower|street|"
                      r"registration|investor|www\.|@|\d{3,}|bid/|issue|offer|compan(?:y|ies) secretary|book running|"
                      r"registrar|syndicate|legal|advis(?:or|er)s? to|statutory|auditor|stock exchange|\\bbse\\b|\\bnse\\b|reserve bank|"
                      r"securities and exchange board|ministry|depositor|national securities|central depository", re.I)
_BRLM_HDR = re.compile(r"^\s*(?:ALL\s+)?BOOK\s*RUNNING\s*LEAD\s*MANAGERS?(?:\s*\([^)]*\))?(?:\s+TO\s+THE\s+(?:ISSUE|OFFER))?\s*[:\-]?\s*$", re.I)
_REG_HDR = re.compile(r"^\s*REGISTRAR\s+TO\s+THE\s+(?:ISSUE|OFFER)(?:\s*\([^)]*\))?\s*[:\-]?\s*$", re.I)
# SEBI registration number of a Registrar to an Issue (e.g. INR000004058); BRLMs hold INM… numbers.
_INR_NO = re.compile(r"\bINR\s?\d{9}\b")
# SEBI-registered Registrars to an Issue that commonly appear in mainboard offer documents. Used only to rank
# candidates; an unlisted registrar is still extracted.
_KNOWN_RTA = re.compile(r"kfin|karvy|link\s*intime|mufg\s*intime|bigshare|cameo\s+corporate|skyline\s+financial|purva\s+sharegistry|"
                        r"maashitla|integrated\s+(?:registry|enterprises)|alankit|satellite\s+corporate|beetal|datamatics|"
                        r"sharex|adroit\s+corporate|mas\s+services|niche\s+technologies|cil\s+securities|"
                        r"venture\s+capital\s+and\s+corporate|intime\s+spectrum", re.I)
_ORG_NAME = re.compile(r"((?:[A-Z][A-Za-z0-9.&'\-]*\s+(?:(?:and|of|&)\s+)?){1,7}(?:Private\s+Limited|Limited|Ltd\.?))")
_STOP_HDR = re.compile(r"^\s*(?:REGISTRAR|SYNDICATE|LEGAL|BANKER|STATEMENT|INDEPENDENT|AUDITOR|ESCROW|SPONSOR|BID/|SELF|ISSUER|"
                       r"DESIGNATED|ADVISOR|COMPLIANCE|COMPANY SECRETARY|CHIEF FINANCIAL|BOOK BUILDING|REFUND|PUBLIC OFFER|"
                       r"MONITORING|CREDIT|INTER-?SE|INTERSE|CERTIFIED|BROKER|SCSB|GRIEVANCE|SECTION| )", re.I)


def _lines_of(text: str) -> list[str]:
    t = re.sub(r"\(cid:\d+\)", " ", text.replace("|", "\n"))
    out = []
    for ln in t.split("\n"):
        s = collapse_ws(ln)
        if s and s != "None":
            out.append(s)
    return out


def _org_names(lines: list[str]) -> list[str]:
    names: list[str] = []
    i = 0
    while i < len(lines):
        s = lines[i].strip("*•·-– ")
        if i + 1 < len(lines) and re.search(r"(?:Private|Pvt\.?|Advisors|and|&|India)$", s) and re.fullmatch(r"(?:Limited|Ltd\.?|LLP)\.?", lines[i + 1].strip()):
            s = f"{s} {lines[i + 1].strip()}"
            i += 1
        i += 1
        if 6 <= len(s) <= 110 and _ORG.match(s) and not _NOT_ORG.search(s):
            names.append(s)
    return names


def _block_after(pages: list[str], hdr: re.Pattern[str], limit_pages: int, max_lines: int = 70) -> list[tuple[int, list[str], list[str]]]:
    """For each header line found, (page, following lines up to the next section header, all lines of that page)."""
    res = []
    for i in range(min(len(pages), limit_pages)):
        lines = _lines_of(pages[i])
        for j, ln in enumerate(lines):
            if hdr.match(ln):
                blk = []
                for k in lines[j + 1: j + 1 + max_lines]:
                    if _STOP_HDR.match(k) and not hdr.match(k):
                        break
                    blk.append(k)
                res.append((i + 1, blk, lines))
    return res


def _intermediaries(pages: list[str], limit_pages: int) -> list[TermHit]:
    out: list[TermHit] = []
    for pg, blk, _ in _block_after(pages, _BRLM_HDR, limit_pages):
        names = _org_names(blk)
        if names:
            for n in dict.fromkeys(names):
                out.append(TermHit("book_running_lead_manager", n, pg, n, None, 0.7))
            break
    # Registrar, rule 1 (most reliable): SEBI registration numbers separate the roles. A Registrar to an
    # Issue holds an "INR…" number, a merchant banker (BRLM) an "INM…" number. Cover pages are two-column
    # tables whose extracted text interleaves columns, so the block after the "REGISTRAR" header can start
    # with a BRLM; anchoring on the INR number avoids that. The name is the last organisation name between
    # the previous registration number and this one.
    brlm_names = {h.value.lower() for h in out if h.field == "book_running_lead_manager"}
    inr: list[tuple[str, int]] = []          # (name, page) candidates anchored on an INR registration number
    for i in range(min(len(pages), limit_pages)):
        t = _clean_page(pages[i])
        for m in _INR_NO.finditer(t):
            prev = max(t.rfind("INM", 0, m.start()), t.rfind("INR", 0, m.start()), m.start() - 900, 0)
            window = t[prev:m.start()]
            for om in _ORG_NAME.finditer(window):
                c = re.sub(r"^IN[MR]\s?\d{6,}\s+", "", om.group(1).strip())   # drop the previous entity's SEBI number
                # "(formerly Link Intime India Private Limited)" is a former name, not the registrar's name.
                before = window[max(0, om.start() - 25):om.start()].lower()
                if not c or re.match(r"(?i)formerly\b", c) or "formerly" in before or "erstwhile" in before:
                    continue
                if not _NOT_ORG.search(c) and c.lower() not in brlm_names:
                    inr.append((c, i + 1))
        if inr:
            break
    # Rule 2: the block after the "REGISTRAR TO THE OFFER" header, skipping names that are BRLMs.
    blk_c: list[tuple[str, int]] = []
    for pg, blk, _ in _block_after(pages, _REG_HDR, limit_pages, max_lines=14):
        blk_c = [(n, pg) for n in _org_names(blk) if n.lower() not in brlm_names]
        if blk_c:
            break
    # Choose: a recognised Registrar-to-an-Issue firm is preferred (a prior, not a filter), then the INR anchor,
    # then the header block. A lead manager's name is never accepted.
    known_inr = [c for c in inr if _KNOWN_RTA.search(c[0])]
    known_blk = [c for c in blk_c if _KNOWN_RTA.search(c[0])]
    for cands, pick, conf in ((known_inr, 0, 0.9), (known_blk, 0, 0.85), (inr, 0, 0.8), (blk_c, 0, 0.7)):
        if cands:
            name, pg = cands[pick]
            out.append(TermHit("registrar", name, pg, name, None, conf))
            break
    if not any(h.field == "registrar" for h in out):
        pat = re.compile(r"REGISTRAR\s+TO\s+THE\s+(?:ISSUE|OFFER)\s*[:\-]?\s*((?:[A-Z][A-Za-z.&\-']*\s+){1,6}(?:Limited|Ltd\.?|Private Limited|LLP))", re.I)
        for i in range(min(len(pages), limit_pages)):
            t = _clean_page(pages[i])
            m = pat.search(t)
            if m and not _NOT_ORG.search(m.group(1)) and len(re.findall(r"Limited|Ltd", m.group(1))) == 1 \
                    and m.group(1).strip().lower() not in brlm_names:
                out.append(TermHit("registrar", m.group(1).strip(), i + 1, _quote(t, m.start(), m.end(), 0, 0), None, 0.7))
                break
    return out


# --------------------------------------------------------------------------------------------- objects of the issue
_PURPOSE = re.compile(r"repay|prepay|working capital|capital expenditure|general corporate|funding|acquisition|investment in|"
                      r"purchase of|setting up|expansion|development|brand|marketing|augment|technology|inorganic|business growth|"
                      r"lending|capital base|debt|construction|plant|machinery|equipment|research|infrastructure|"
                      r"incremental|unidentified|strategic", re.I)
_SKIP_LABEL = re.compile(r"^(?:no\.|number|total|gross|net proceeds|less|issue expenses|offer expenses|particulars|sr\b|s\.? ?no|source|add)", re.I)
_UNIT_HDR = re.compile(rf"(?:\(|\b)(?:all\s+amounts?\s+(?:are\s+)?)?(?:in\s+)?(?:(?:₹|Rs\.?|INR|`|[&@%]|€|Rupees|Indian\s+Rupees)\s*)?(?:in\s+)?{_UNIT}\b", re.I)
_OBJ_ROW = re.compile(
    r"^\s*(?:\(?[A-Za-z0-9]{1,3}[.)]\s+)?(?P<label>[A-Za-z][A-Za-z0-9 ,/&()'’\-.*:]{12,220}?)\s+(?P<nums>(?:\(?\d[\d,]*(?:\.\d+)?\)?\s*\*{0,3}\s*){1,4})$")


def _objects(pages: list[str], span: SectionSpan | None) -> list[TermHit]:
    """First 'proposed utilisation' table of the Objects chapter: rows whose label names a purpose and that end in
    numbers. Rows are only collected after a table header ('Particulars', 'Requirement of funds', unit line) and the
    scan stops at the first 'Total' row. Amount is converted to crore only if one unambiguous amount and a unit exist."""
    if span is None:
        return []
    out: list[TermHit] = []
    seen: set[str] = set()
    unit: str | None = None
    armed = False
    for pg in range(span.page_start, min(span.page_end, span.page_start + 11) + 1):
        raw = re.sub(r"\(cid:\d+\)", " ", pages[pg - 1].replace("|", "  "))
        for ln in raw.split("\n"):
            s = ln.strip()
            if not s:
                continue
            mu = _UNIT_HDR.search(s) if len(s) < 120 else None
            if mu and re.search(r"\b(in|amounts?)\b|[\u20b9`@&]|rs\.?|inr", s, re.I) and not re.search(r"\d{3,}", s):
                unit = unit_label(mu.group(1)) or unit
                armed = True
                continue
            if re.match(r"(?:S\.?\s*No|Sr\.?\s*No|Particulars|Requirement of funds|Objects?\b)", s, re.I) and len(s) < 120:
                armed = True
                continue
            if not armed:
                continue
            m = _OBJ_ROW.match(s)
            if not m:
                continue
            label = collapse_ws(m.group("label")).rstrip(" .:*")
            if re.match(r"total", label, re.I) and out:
                return out
            if _SKIP_LABEL.match(label) or not _PURPOSE.search(label) or not (3 <= len(label.split()) <= 25):
                continue
            if re.search(r"[a-z]\.\s+[A-Z]", label) or re.search(r"\bNone\b", label):
                continue
            nums = [parse_number(x.strip("()* ")) for x in m.group("nums").split()]
            nums = [n for n in nums if n is not None]
            if not nums or any(n > 1e9 for n in nums):
                continue
            key = label.lower()[:60]
            if key in seen:
                continue
            seen.add(key)
            amt = nums[0] if len(set(nums)) == 1 else None
            cr = to_crore(amt, unit) if (amt is not None and unit) else None
            note = None if cr is not None else ("unit not stated near the table" if unit is None else "multiple differing amount columns; not collapsed")
            out.append(TermHit("object_of_issue", {"purpose": label, "amounts_as_printed": nums, "amount_cr": cr},
                               pg, collapse_ws(s), unit, 0.6 if cr is not None else 0.5, note))
            if len(out) >= 12:
                return out
    return out


# --------------------------------------------------------------------------------------------- promoter holding
_PH_HOLD = re.compile(
    rf"PROMOTERS?(?:\s+(?:AND|&)\s+(?:THE\s+)?PROMOTER\s+GROUP(?:\s+MEMBERS)?)?[^.%]{{0,120}}?\b(?:HOLDS?|HOLDING|HELD)\b[^.%]{{0,120}}?"
    rf"(?<![\d.])(\d{{1,3}}(?:\.\d{{1,2}})?)\s*%\s*(?:OF\s+)?(?:THE\s+|OUR\s+)?[^.%]{{0,100}}?(?:SHARE\s+CAPITAL|EQUITY\s+SHARES|SHAREHOLDING)", re.I)
_COMPARATOR = re.compile(r"(?:MORE\s+THAN|LESS\s+THAN|AT\s+LEAST|ATLEAST|NOT\s+(?:LESS|MORE)|UP\s*TO|MINIMUM|MAXIMUM|ABOVE|BELOW|OVER|UNDER)\s*(?:[\d.]+\s*%\s*)?$", re.I)
_POST = re.compile(r"POST[- ]?(?:OFFER|ISSUE)|AFTER\s+(?:THE\s+)?(?:COMPLETION\s+OF\s+)?(?:THE\s+)?(?:OFFER|ISSUE)|FOLLOWING\s+(?:THE\s+)?(?:COMPLETION\s+OF\s+)?(?:THE\s+)?(?:OFFER|ISSUE)|UPON\s+(?:THE\s+)?(?:COMPLETION|LISTING)", re.I)
_PH_EXCL = re.compile(r"CONTRIBUTION|LOCK-?\\s?IN|CONSENT|PLEDG|ENCUMB|MORTGAGE|ESOP|MINIMUM|ELIGIBLE|\\bEXCEED|AT\\s+LEAST|NOT\\s+(?:LESS|MORE)|REQUIRE", re.I)
_PRE = re.compile(r"PRE[- ]?(?:OFFER|ISSUE)|AS\s+OF\s+THE\s+DATE|CURRENTLY|AS\s+ON\s+THE\s+DATE|AS\s+AT\s+THE\s+DATE", re.I)


def _promoter_holding(pages: list[str], limit_pages: int) -> list[TermHit]:
    pre = post = None
    for i in range(min(len(pages), limit_pages)):
        t = _clean_page(pages[i])
        for m in _PH_HOLD.finditer(t):
            sentence = m.group(0)
            before = t[max(0, m.start(1) - 40): m.start(1)]
            if _PH_EXCL.search(t[max(0, m.start() - 100): m.end() + 60]):
                continue
            if _COMPARATOR.search(t[max(0, m.start(1) - 30): m.start(1)]) or re.search(r"\b(?:Group Company|Investor|Selling Shareholder)", sentence, re.I):
                continue
            v = parse_number(m.group(1))
            if v is None or not (0 < v <= 100):
                continue
            ctx = t[max(0, m.start() - 120): m.end() + 120]
            hit = TermHit("", v, i + 1, _quote(t, m.start(), m.end(), 0, 0), "percent", 0.6)
            if _POST.search(sentence) or (_POST.search(ctx) and not _PRE.search(ctx)):
                if post is None:
                    hit.field = "promoter_holding_post_pct"
                    post = hit
            elif _PRE.search(ctx) or not _POST.search(ctx):
                if pre is None:
                    hit.field = "promoter_holding_pre_pct"
                    hit.note = None if _PRE.search(ctx) else "stated as current holding (no explicit pre-offer wording)"
                    pre = hit
        if pre and post:
            break
    return [h for h in (pre, post) if h]


# --------------------------------------------------------------------------------------------- orchestration
def extract_terms(pages: list[str], sections: list[SectionSpan] | None = None) -> list[TermHit]:
    """Run every extractor. `sections` (from segment()) only narrows where objects are searched."""
    secs = {s.key: s for s in (sections or [])}
    n = len(pages)
    cover = _scan_pages(pages, 1, min(n, 14))
    front = _scan_pages(pages, 1, min(n, 90))
    out: list[TermHit] = []
    kind, kpg, kq = detect_document_kind(pages)
    if kind:
        out.append(TermHit("document_kind", kind, kpg, kq, None, 0.8))
    out += _price_band(cover) or _price_band(front)
    if not any(h.field == 'price_band' for h in out):
        out += _price_band(_scan_pages(pages, 1, min(n, 200)))
    out += _face_value(_scan_pages(pages, 1, min(n, 6))) or _face_value(front)
    out += _lot_size(cover) or _lot_size(front)
    out += _issue_size(front)
    out += _offer_size(cover) or _offer_size(front)
    out += _dates(cover)
    out += _intermediaries(pages, min(n, 120))
    out += _objects(pages, secs.get("objects_of_the_offer"))
    lim = secs["capital_structure"].page_end if "capital_structure" in secs else min(n, 120)
    out += _promoter_holding(pages, max(40, lim))
    return out
