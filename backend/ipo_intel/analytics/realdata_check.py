"""Run the ratio engine over data/processed (Ghosh et al. 2024) and print computability shares.
Units there are unknown, so only unit-cancelling ratios are expected. Usage:
    python -m ipo_intel.analytics.realdata_check [processed_dir]
Numbers are computed at run time; none are stored in the product."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from ipo_intel.analytics.ratios import compute_ratios
from ipo_intel.analytics.types import FinLine

DEFAULT_DIR = Path(__file__).resolve().parents[3] / "data" / "processed"


def run(processed: Path = DEFAULT_DIR) -> dict[str, float]:
    df = pd.read_parquet(processed / "ipo_financials.parquet")
    n = df["ipo_id"].nunique()
    counts: dict[str, int] = {}
    for _, g in df.groupby("ipo_id"):
        lines = [FinLine(line_item=r.metric, value=r.value, unit=r.unit, period_index=int(r.period_index))
                 for r in g.itertuples()]
        for k, v in compute_ratios(lines).items():
            counts[k] = counts.get(k, 0) + (v.value is not None)
    return {"n_ipos_with_financials": n, **{k: v / n for k, v in sorted(counts.items())}}


if __name__ == "__main__":
    res = run(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR)
    print(f"IPOs with any financial line: {res.pop('n_ipos_with_financials')}")
    for k, v in res.items():
        print(f"{k:28s} {v:6.1%}")
