"""Canonical ICDR section keys and the heading vocabulary used to recognise them in DRHP/RHP/prospectus text.
Issues/offers are spelled both ways (older documents say 'ISSUE', post-2018 documents say 'OFFER')."""
from __future__ import annotations

import re

SECTION_KEYS: list[str] = [
    "cover", "definitions", "risk_factors", "summary", "the_offer", "capital_structure", "objects_of_the_offer",
    "basis_for_offer_price", "industry_overview", "our_business", "key_regulations", "history_corporate_structure",
    "our_management", "promoters", "group_companies", "dividend_policy", "restated_financials",
    "other_financial_information", "capitalisation", "mdna", "financial_indebtedness", "outstanding_litigation",
    "government_approvals", "other_regulatory_disclosures", "offer_structure", "offer_procedure", "articles",
    "material_contracts", "declaration",
]

SECTION_TITLES: dict[str, str] = {
    "cover": "Cover page", "definitions": "Definitions and abbreviations", "risk_factors": "Risk factors",
    "summary": "Summary of the offer document", "the_offer": "The offer", "capital_structure": "Capital structure",
    "objects_of_the_offer": "Objects of the offer", "basis_for_offer_price": "Basis for offer price",
    "industry_overview": "Industry overview", "our_business": "Our business",
    "key_regulations": "Key regulations and policies", "history_corporate_structure": "History and certain corporate matters",
    "our_management": "Our management", "promoters": "Our promoters and promoter group",
    "group_companies": "Our group companies", "dividend_policy": "Dividend policy",
    "restated_financials": "Financial information (restated)", "other_financial_information": "Other financial information",
    "capitalisation": "Capitalisation statement", "mdna": "Management's discussion and analysis",
    "financial_indebtedness": "Financial indebtedness", "outstanding_litigation": "Outstanding litigation and material developments",
    "government_approvals": "Government and other approvals", "other_regulatory_disclosures": "Other regulatory and statutory disclosures",
    "offer_structure": "Offer structure", "offer_procedure": "Offer procedure", "articles": "Main provisions of the articles of association",
    "material_contracts": "Material contracts and documents for inspection", "declaration": "Declaration",
}

_OFFER = r"(?:OFFER|ISSUE)"

# key -> (regex alternatives matched against the whole cleaned, upper-cased heading line, tier)
# tier 1 = the canonical chapter title, tier 2 = a looser variant (scored lower).
HEADINGS: dict[str, list[tuple[str, int]]] = {
    "definitions": [(r"DEFINITIONS?(?: AND ABBREVIATIONS?)?", 1), (r"DEFINITIONS?,? ABBREVIATIONS?(?: AND (?:INDUSTRY )?(?:TERMS|GLOSSARY))?", 1),
                    (r"GENERAL", 2)],
    "risk_factors": [(r"RISK ?FACTORS?", 1)],
    "summary": [(rf"SUMMARY OF (?:THE )?(?:{_OFFER} DOCUMENT|PROSPECTUS|RED HERRING PROSPECTUS|DRAFT RED HERRING PROSPECTUS|"
                 rf"{_OFFER} DOCUMENT)", 1),
                (rf"(?:{_OFFER} DOCUMENT|PROSPECTUS) SUMMARY", 1), (r"SUMMARY", 1),
                (r"SUMMARY OF (?:THE )?(?:INDUSTRY|BUSINESS)(?: AND (?:BUSINESS|INDUSTRY))?(?:,? (?:STRENGTHS|STRATEGY)(?: AND STRATEGY)?)?", 2),
                (r"SUMMARY (?:OF )?(?:FINANCIAL|RESTATED)[A-Z ,]*", 2)],
    "the_offer": [(rf"THE {_OFFER}", 1), (rf"{_OFFER} (?:DETAILS|SIZE)", 2), (rf"THE {_OFFER} AT A GLANCE", 2)],
    "_general_information": [(r"GENERAL INFORMATION", 1)],
    "capital_structure": [(r"(?:OUR )?CAPITAL STRUCTURE", 1)],
    "objects_of_the_offer": [(rf"OBJECTS? OF THE {_OFFER}", 1), (rf"OBJECTS? OF THE {_OFFER}S?", 1), (r"USE OF (?:NET )?PROCEEDS", 2)],
    "basis_for_offer_price": [(rf"BASIS (?:FOR|OF) (?:THE )?{_OFFER} PRICE", 1)],
    "_tax_benefits": [(r"STATEMENT OF (?:SPECIAL )?TAX BENEFITS", 1)],
    "industry_overview": [(r"(?:OUR )?INDUSTRY OVERVIEW", 1), (r"INDUSTRY (?:OVERVIEW|OUTLOOK)", 1), (r"OVERVIEW OF (?:THE )?(?:\w+ )?INDUSTRY", 2)],
    "our_business": [(r"OUR BUSINESS", 1), (r"BUSINESS OVERVIEW", 2), (r"BUSINESS", 2)],
    "key_regulations": [(r"(?:KEY )?(?:INDUSTRY )?REGULATIONS(?: AND POLICIES| AND (?:GOVERNMENT )?APPROVALS)?", 1),
                        (r"KEY INDUSTRY REGULATIONS AND POLICIES", 1), (r"REGULATIONS AND POLICIES IN INDIA", 1)],
    "history_corporate_structure": [(r"HISTORY AND (?:CERTAIN )?CORPORATE (?:MATTERS|STRUCTURE)", 1),
                                    (r"OUR HISTORY AND CERTAIN CORPORATE MATTERS", 1)],
    "our_management": [(r"OUR MANAGEMENT", 1), (r"MANAGEMENT", 2)],
    "promoters": [(r"OUR PROMOTERS?(?: AND (?:THE )?PROMOTER GROUPS?)?", 1), (r"PROMOTERS? AND PROMOTER GROUPS?", 1)],
    "group_companies": [(r"(?:OUR )?GROUP (?:COMPANIES|ENTITIES)", 1), (r"OUR GROUP COMPANIES AND (?:GROUP )?ENTITIES", 1)],
    "dividend_policy": [(r"DIVIDEND (?:POLICY|DISTRIBUTION POLICY)", 1), (r"DIVIDENDS", 2)],
    "restated_financials": [(r"FINANCIAL (?:STATEMENTS|INFORMATION)(?: OF [A-Z0-9&.,() ]{3,40})?", 1),
                            (r"(?:RESTATED )?(?:CONSOLIDATED )?(?:FINANCIAL (?:INFORMATION|STATEMENTS)|SUMMARY (?:STATEMENTS?|FINANCIAL INFORMATION))"
                             r"(?: (?:AS RESTATED|FOR [A-Z0-9&.,() ]{3,40}))?", 2),
                            (r"RESTATED (?:CONSOLIDATED |STANDALONE |UNCONSOLIDATED )*(?:FINANCIAL (?:INFORMATION|STATEMENTS)|SUMMARY STATEMENTS?)[A-Z0-9&.,() ]{0,40}", 2),
                            (r"(?:INDEPENDENT )?AUDITORS?['’]?S?['’]? (?:EXAMINATION )?REPORT(?: ON| AND)?[A-Z0-9&.,()'’ -]{0,70}", 2)],
    "other_financial_information": [(r"OTHER FINANCIAL INFORMATION", 1)],
    "capitalisation": [(r"CAPITALI[SZ]ATION STATEMENT", 1), (r"STATEMENT OF CAPITALI[SZ]ATION", 1)],
    "mdna": [(r"MANAGEMENT['’]?S DISCUSSION AND ANALYSIS(?: OF (?:FINANCIAL CONDITION|FINANCIAL (?:POSITION|CONDITIONS?))?(?: AND RESULTS OF OPERATIONS?)?)?", 1),
             (r"MANAGEMENT['’]?S DISCUSSION(?: AND ANALYSIS)?", 1)],
    "financial_indebtedness": [(r"(?:FINANCIAL )?INDEBTEDNESS|STATEMENT OF FINANCIAL INDEBTEDNESS", 1), (r"FINANCIAL INDEBTEDNESS", 1)],
    "outstanding_litigation": [(r"OUTSTANDING LITIGATIONS?(?: AND (?:OTHER )?MATERIAL DEVELOPMENTS)?(?: AND (?:OTHER )?(?:MATERIAL )?DEFAULTS)?", 1),
                               (r"LEGAL AND OTHER INFORMATION", 2), (r"OUTSTANDING LITIGATION[A-Z ,]*", 2)],
    "government_approvals": [(r"GOVERNMENT AND OTHER (?:STATUTORY |REGULATORY )?APPROVALS", 1), (r"GOVERNMENT APPROVALS", 1),
                             (r"LICENSES AND APPROVALS|GOVERNMENT AND OTHER APPROVALS", 1)],
    "other_regulatory_disclosures": [(r"OTHER REGULATORY AND STATUTORY DISCLOSURES", 1), (r"REGULATORY AND STATUTORY DISCLOSURES", 1),
                                     (r"OTHER REGULATORY DISCLOSURES", 1)],
    "offer_structure": [(rf"{_OFFER} STRUCTURE", 1)],
    "offer_procedure": [(rf"{_OFFER} PROCEDURE", 1), (rf"(?:ALLOTMENT|{_OFFER}) PROCEDURE", 2)],
    "articles": [(r"MAIN PROVISIONS OF (?:THE )?ARTICLES OF ASSOCIATION(?: OF [A-Z ]+)?", 1), (r"DESCRIPTION OF EQUITY SHARES AND TERMS OF ARTICLES OF ASSOCIATION", 1)],
    "material_contracts": [(r"MATERIAL CONTRACTS AND DOCUMENTS FOR INSPECTION", 1), (r"LIST OF MATERIAL DOCUMENTS|DOCUMENTS FOR INSPECTION", 2)],
    "declaration": [(r"DECLARATION", 1)],
    "_terms": [(rf"TERMS OF THE {_OFFER}|TERMS OF (?:THE )?(?:{_OFFER} )?SECURITIES", 1)],
    "_forward_looking": [(r"FORWARD[- ]LOOKING STATEMENTS?", 1), (r"PRESENTATION OF FINANCIAL(?:,? INDUSTRY)? AND (?:USE OF )?MARKET DATA", 1),
                         (r"(?:CERTAIN )?(?:CONVENTIONS|CURRENCY)[A-Z ,]*", 2)],
}

COMPILED: dict[str, list[tuple[re.Pattern[str], int]]] = {
    k: [(re.compile(p, re.I), t) for p, t in v] for k, v in HEADINGS.items()}

# ordering (rank) used as a soft constraint; variants swap pairs seen to be interchangeable across ICDR vintages
ORDER: list[str] = [
    "cover", "definitions", "_forward_looking", "risk_factors", "summary", "the_offer", "_general_information",
    "capital_structure", "objects_of_the_offer", "basis_for_offer_price", "_tax_benefits", "industry_overview",
    "our_business", "key_regulations", "history_corporate_structure", "our_management", "promoters",
    "group_companies", "dividend_policy", "restated_financials", "other_financial_information", "capitalisation",
    "mdna", "financial_indebtedness", "outstanding_litigation", "government_approvals", "other_regulatory_disclosures",
    "offer_structure", "offer_procedure", "articles", "material_contracts", "declaration",
]
# interchangeable pairs: (a, b) may appear as a..b or b..a
ORDER_SWAPS: list[tuple[str, str]] = [("risk_factors", "summary"), ("mdna", "financial_indebtedness"),
                                      ("promoters", "group_companies")]

_PREFIX = re.compile(r"^(?:SECTION|CHAPTER|PART)\s+(?:[IVXLC]+|\d+|[A-Z])\s*[:\-–—.]*\s*", re.I)
_TRAIL = re.compile(r"[\s:.\-–—]+$")
_CONT = re.compile(r"\s*\((?:CONTINUED|CONTD\.?|CONT\.?)\)\s*$", re.I)
_LEADER = re.compile(r"(?:\.{3,}|(?:\s\.){3,}|_{3,}|…{2,})")
_ONLY_PAGENO = re.compile(r"[\s•\-–—]*(?:\d{1,4}|[ivxlc]{1,6})[\s•\-–—]*$", re.I)


def clean_heading_line(line: str) -> tuple[str, bool]:
    """Returns (cleaned upper-case line, had_section_prefix)."""
    s = re.sub(r"\s+", " ", re.sub(r"\(cid:\d+\)", "-", line.replace("\u00a0", " "))).strip()
    had = False
    m = _PREFIX.match(s)
    if m:
        s, had = s[m.end():], True
    s = _CONT.sub("", s)
    s = _TRAIL.sub("", s)
    return s.upper(), had


def match_heading(line: str) -> tuple[str, int, bool] | None:
    """Match a stand-alone line to (key, tier, had_section_prefix); None if not a known heading."""
    if len(line) > 140:
        return None
    s, had = clean_heading_line(line)
    if not s or len(s) < 3:
        return None
    best: tuple[str, int] | None = None
    for key, pats in COMPILED.items():
        for pat, tier in pats:
            if pat.fullmatch(s):
                if best is None or tier < best[1]:
                    best = (key, tier)
                break
    if best is None:
        return None
    return best[0], best[1], had


def is_toc_line(line: str) -> tuple[str, int] | None:
    """A table-of-contents entry 'TITLE ........ 123' -> (title, printed page)."""
    s = line.strip()
    m = re.match(r"^(.*?)(?:\s*(?:\.{2,}|(?:\s\.){2,}|…+|_{2,})\s*|\s{3,}|\t)\s*(\d{1,4})\s*$", s)
    if not m:
        m2 = re.match(r"^(.{6,}?[A-Za-z\)])\s+(\d{1,4})\s*$", s) if re.search(r"[A-Z]{4}", s) else None
        if not m2 or (s.upper() != s and not _LEADER.search(s)):
            return None
        m = m2
    title = m.group(1).strip(" .…_-")
    if len(title) < 4:
        return None
    return title, int(m.group(2))
