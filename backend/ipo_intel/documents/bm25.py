"""In-process BM25 (Okapi) over document pages. No external service, no stored index."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

_TOKEN = re.compile(r"[a-z0-9₹]+(?:[.,][0-9]+)*")
_STOP = frozenset("""a an and are as at be been by for from has have in into is it its of on or that the their this to was were
which with our we us you your shall will may any such not but than also these those they them if can""".split())


def tokenize(text: str) -> list[str]:
    toks = _TOKEN.findall(text.lower().replace("’", "'"))
    return [t for t in toks if t not in _STOP and len(t) > 1 or t.isdigit()]


@dataclass
class BM25Index:
    page_nos: list[int]
    tfs: list[Counter]
    lengths: list[int]
    df: Counter
    avgdl: float
    k1: float = 1.5
    b: float = 0.75

    @classmethod
    def build(cls, pages: dict[int, str]) -> "BM25Index":
        page_nos = sorted(pages)
        tfs = [Counter(tokenize(pages[p])) for p in page_nos]
        lengths = [sum(tf.values()) for tf in tfs]
        df: Counter = Counter()
        for tf in tfs:
            df.update(tf.keys())
        avg = (sum(lengths) / len(lengths)) if lengths else 0.0
        return cls(page_nos, tfs, lengths, df, avg)

    def score(self, query: str) -> list[tuple[int, float]]:
        q = tokenize(query)
        n = len(self.page_nos)
        if not q or n == 0:
            return []
        out: list[tuple[int, float]] = []
        idf = {t: math.log(1 + (n - self.df.get(t, 0) + 0.5) / (self.df.get(t, 0) + 0.5)) for t in set(q)}
        for pn, tf, dl in zip(self.page_nos, self.tfs, self.lengths):
            s = 0.0
            for t, w in idf.items():
                f = tf.get(t, 0)
                if f:
                    s += w * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1)))
            if s > 0:
                out.append((pn, s))
        out.sort(key=lambda x: (-x[1], x[0]))
        return out


def snippet(text: str, query: str, width: int = 280) -> str:
    """A window of the page around the densest cluster of query terms."""
    flat = re.sub(r"\s+", " ", text)
    terms = {t for t in tokenize(query)}
    if not terms or not flat:
        return flat[:width]
    low = flat.lower()
    best_pos, best_n = 0, -1
    step = max(40, width // 4)
    for pos in range(0, max(1, len(flat) - width // 2), step):
        win = low[pos:pos + width]
        n = sum(1 for t in terms if t in win)
        if n > best_n:
            best_pos, best_n = pos, n
    start = max(0, best_pos - 20)
    return ("…" if start else "") + flat[start:start + width].strip() + ("…" if start + width < len(flat) else "")
