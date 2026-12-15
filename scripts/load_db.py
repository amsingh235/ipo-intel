"""Load open datasets and vendor exports into the database.

Examples (test DB first; the integrator runs the product DB):
  python scripts/load_db.py --db-url postgresql+psycopg://ipo:ipo@localhost:5432/ipo_intel_t_data --create --ghosh --iposcouter
  python scripts/load_db.py --vendor /path/to/export --vendor-name "Prime" --license-note "Licence no. ..."

Each load is idempotent: running it twice gives the same row counts. Prints a JSON summary.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ipo_intel.config import settings
from ipo_intel.db import create_all, session_scope
from ipo_intel.ingest import import_vendor_csv, load_ghosh, load_iposcouter

IPOSCOUTER_DEFAULT = Path(__file__).resolve().parents[1] / "data" / "external" / "iposcouter" / "ipo_gmp_vs_listing_2026.csv"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db-url", default=None, help="SQLAlchemy URL (default: settings().database_url)")
    p.add_argument("--create", action="store_true", help="create tables first (ipo_intel.db.create_all)")
    p.add_argument("--ghosh", action="store_true", help="load Ghosh 2024 parquet from data/processed")
    p.add_argument("--iposcouter", nargs="?", const=str(IPOSCOUTER_DEFAULT), default=None, metavar="CSV",
                   help="load IPO Scouter GMP-vs-listing CSV (default path if no value is given)")
    p.add_argument("--vendor", type=Path, default=None, metavar="DIR",
                   help="folder holding the canonical vendor CSVs (see docs/DATA_SPEC.md)")
    p.add_argument("--vendor-name", default=None, help="vendor name, stored on the Source row")
    p.add_argument("--license-note", default=None, help="licence text for the vendor Source row")
    args = p.parse_args(argv)

    if args.vendor and not (args.vendor_name and args.license_note):
        p.error("--vendor requires --vendor-name and --license-note")

    url = args.db_url or settings().database_url
    out: dict[str, object] = {"db": url.split("@")[-1]}
    if args.create:
        create_all(url)
        out["created"] = True
    with session_scope(url) as s:
        if args.ghosh:
            out["ghosh"] = load_ghosh(s)
        if args.iposcouter:
            out["iposcouter"] = load_iposcouter(s, Path(args.iposcouter))
        if args.vendor:
            rep = import_vendor_csv(s, args.vendor, vendor=args.vendor_name, license_note=args.license_note)
            out["vendor"] = rep.model_dump(mode="json")
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
