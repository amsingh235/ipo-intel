"""Text normalisation shared by quote verification, search and the extractors."""
from __future__ import annotations

import re
import unicodedata

_QUOTES = {"‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "´": "'",
           "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "«": '"', "»": '"'}
_DASHES = dict.fromkeys(["‐", "‑", "‒", "–", "—", "―", "−", "­"], "-")
_TRANS = str.maketrans({**_QUOTES, **_DASHES})
# rupee spellings: the symbol, 'Rs.', 'Rs ', 'INR', '`' (a common PDF glyph for the rupee sign) -> 'inr'
_RUPEE = re.compile(r"(?:₹|\brs\b\.?|\binr\b|`)", re.I)
_WS = re.compile(r"\s+")
_PUNCT_DROP = re.compile(r"[\s\-•·|*]+")


def norm_basic(s: str) -> str:
    """Unicode-normalised, quote/dash-unified, lower-case text with single spaces."""
    s = unicodedata.normalize("NFKC", s).translate(_TRANS)
    s = _RUPEE.sub(" inr ", s.lower())
    return _WS.sub(" ", s).strip()


def norm_compact(s: str) -> str:
    """Like norm_basic but with every space/hyphen/bullet/pipe removed: robust to line-wrap hyphenation,
    justified-text spacing and table separators. Used for the 'normalized' and 'fuzzy' quote tiers."""
    return _PUNCT_DROP.sub("", norm_basic(s))


def collapse_ws(s: str) -> str:
    return _WS.sub(" ", s).strip()


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def parse_number(s: str) -> float | None:
    """'1,234.56' -> 1234.56; returns None for anything that is not a plain number."""
    m = _NUM.fullmatch(s.strip())
    if not m:
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


UNIT_TO_CRORE = {"crore": 1.0, "crores": 1.0, "cr": 1.0, "million": 0.1, "millions": 0.1, "mn": 0.1,
                 "lakh": 0.01, "lakhs": 0.01, "lac": 0.01, "lacs": 0.01, "billion": 100.0, "bn": 100.0}


def unit_label(word: str | None) -> str | None:
    """'million' -> 'INR million' etc.; None if the word is not a recognised unit."""
    if not word:
        return None
    w = word.lower().rstrip(".")
    if w in ("million", "millions", "mn", "mio"):
        return "INR million"
    if w in ("lakh", "lakhs", "lac", "lacs"):
        return "INR lakh"
    if w in ("crore", "crores", "cr"):
        return "INR crore"
    if w in ("billion", "bn"):
        return "INR billion"
    return None


def to_crore(value: float, unit: str | None) -> float | None:
    if unit is None:
        return None
    w = unit.replace("INR", "").strip().lower()
    f = UNIT_TO_CRORE.get(w)
    return None if f is None else value * f
