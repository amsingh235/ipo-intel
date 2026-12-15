# ingest: data adapters and database loaders

Owner: module 7 (data adapters and loader). Interfaces per `docs/BUILD_PLAN.md` §4.5. Format spec for vendor
exports: `docs/DATA_SPEC.md`.

## What is here

| File | Purpose |
|---|---|
| `load_db.py` | `load_ghosh(session)` loads the Ghosh 2024 parquet files; `load_iposcouter(session, csv_path)` loads the IPO Scouter GMP-vs-listing CSV. |
| `vendor.py` | `import_vendor_csv(session, path, *, vendor, license_note) -> ImportReport`. Validates the canonical vendor CSVs and inserts only valid rows. `ImportReport` and `RejectReason` are Pydantic models. |
| `manual.py` | `create_upcoming`, `add_subscription`, `add_gmp`, and `derive_status` (status from dates relative to today). Manual rows are `unverified` with Source `manual_entry`. |
| `common.py` | NaN-safe coercion (`opt_float`, `opt_date`, `opt_str`, `clean_symbol`), the Source and IPO upserts, and per-IPO child-row clearing. |
| `ghosh2024.py` | Existing adapter that builds the parquet files from the Hugging Face dataset. Not modified by this module. |

## How to run

```
cd /home/user/ipo-intel/backend
/home/user/.venv/bin/python ../scripts/load_db.py --db-url <url> --create --ghosh --iposcouter
/home/user/.venv/bin/python ../scripts/load_db.py --db-url <url> --vendor <folder> --vendor-name "<Vendor>" --license-note "<licence>"
```

Without `--db-url` the script uses `settings().database_url`, which is the product DB. Run the product load only
through the integrator. Each command prints a JSON summary. Every load is idempotent.

Tests: `cd /home/user/ipo-intel/backend && /home/user/.venv/bin/python -m pytest tests/test_ingest*.py -q`. Tests use
SQLite files under `tmp_path`, so no shared DB is touched. Real-row tests read `data/processed/` and skip if it is absent.

## Mappings

### Ghosh et al. 2024 (`load_ghosh`)

- Sources come from `data/processed/source_registry.jsonl`, using the parquet's own `source_id`s:
  `ghosh2024_mainboard_v18` (third_party, grade C, CC BY-NC-SA 4.0, non-commercial) and
  `ghosh2024_gmp_mainboard` (unverified, grade D).
- IPO: `external_key = ipo_id` (`g24:<mapping_key>`), `board = mainboard`. `status = listed` when a listing date exists;
  otherwise derived from the dates. Dates, prices, sizes, lot size, face value, `ofs_fraction` and the retail minimum are copied.
  `quality_flags` come from `data/reports/ipo_quality_flags.parquet` plus the parquet's `ofs_fraction_basis`.
- Subscription: `kind == 'daywise'` gives `issue_day = day`, `is_final = False`. `kind == 'final'` gives `issue_day = None`,
  `is_final = True`, category `total`. `as_of` is NULL because the upstream gives no timestamp.
- Listing: exchange `NSE` takes `listing_price = open = nse_open` (the listing-day opening trade), high, low, close = `nse_close`.
  Exchange `BSE` takes only `close = bse_close`.
- Financials: one row per `(period_index, metric)`, `period_label = p<index>`, `unit = 'unknown'`, `extraction_method = 'dataset'`.
- GMP: `gmp_mid = gmp_rupees`, `timing = unknown`, `observed_on` NULL, tracker `investorgain (via Ghosh 2024)`, `data_class = unverified`.
  Linked to an IPO when the NSE symbol and listing date both match, or when the listing date and normalised name both match,
  and only if exactly one IPO matches. Otherwise `ipo_id` is NULL. The GMP source is replaced as a whole on each run,
  because unlinked rows have no IPO to scope a delete to.

### IPO Scouter (`load_iposcouter`)

- Sources: `iposcouter_gmp_vs_listing_2026` (third_party, grade B) and `iposcouter_gmp_vs_listing_2026_gmp` (unverified, grade D).
  The licence (CC BY 4.0) and the exact attribution string are stored in the source notes. The CSV SHA-256 is recorded.
- IPO: `external_key = isc:<id>`, where `id` is the CSV row number. `board` comes from `segment` (`Mainboard` → `mainboard`,
  `SME` → `sme`). SME rows carry `exchanges = exchange_sme`. Mainboard rows leave `exchanges` NULL, because the dataset does not record it per row.
- `excluded_from_gmp_stats = yes`: the row is kept. `quality_flags` gets `excluded_from_gmp_stats = true` and the reason from `notes`.
  Any GMP values are still written, with the exclusion in the GMP note, so downstream stats must check the flag.
- Listing: `listing_price = open = listing_open_inr`, `close = day1_close_inr`. Exchange is `NSE/BSE` for mainboard rows
  (the dataset does not say which exchange a quote is from) and `exchange_sme` for SME rows. `day1_close_source_note` goes into `quality_flags`.
- GMP: `gmp_low`, `gmp_high`, `gmp_mid` as given. `observed_on = gmp_observed_date`. `timing = bidding` only where the row notes say
  "during bidding" (one row); otherwise `unknown`. The tracker is `IPO Scouter (aggregated from public grey-market trackers)`.

### Vendor CSV (`import_vendor_csv`)

Validation, row rejection with reasons, reference checks, then writes. Full rules in `docs/DATA_SPEC.md`.
Provenance: `vendor_<slug>` (third_party, grade B) and `vendor_<slug>_gmp` (unverified, grade D). GMP is always unverified.

### Manual entries (`manual.py`)

- `create_upcoming` validates with Pydantic (chain of dates, price band, issue price inside band). Status is derived:
  `listed` if the listing date is on or before today; `closed` if the close date is before today; `open` if today is inside
  the bidding window; `upcoming` if bidding opens after today; `rhp_filed`; `drhp_filed`. If no dated milestone on or before
  today exists, it raises `ValueError` rather than guess.
- `add_subscription`: a final reading must not carry `issue_day`; a daywise reading must.
- `add_gmp`: `tracker` is required and non-blank. At least one of low/high/mid is required. `gmp_mid` is computed as the
  midpoint only when both low and high are given, and the note says so.

## Counts from the real run (test DB `ipo_intel_t_data`, Postgres 16)

Loaded with `--create --ghosh --iposcouter`. A second run gave identical counts.

| Table | Rows |
|---|---|
| source | 4 (2 Ghosh, 2 IPO Scouter) |
| ipo | 444 (418 Ghosh + 26 IPO Scouter) |
| company | 444 |
| subscription_snapshot | 4,166 |
| listing_outcome | 858 (832 Ghosh + 26 IPO Scouter) |
| financial_line | 4,279 |
| gmp_observation | 233 (208 Ghosh + 25 IPO Scouter) |
| of which unlinked (ipo_id NULL) | 53 (all Ghosh) |

## Known gaps

- Ghosh: most IPOs have day-wise subscription only to day 2. Final category-wise subscription is absent, so only the final `total` exists.
- Ghosh: financial units are not stated upstream, so every line is `unknown`. Periods are indexed `p0..p5`, not fiscal years.
- Ghosh: no shares outstanding, EPS or post-listing price history, so valuation and return labels cannot be computed from it.
- Ghosh: `lead_managers` is not in the source. The column is NOT NULL, so it holds `[]` and `quality_flags.lead_managers_unavailable = true`.
- Ghosh GMP: 53 of 208 rows could not be linked to an IPO. Most are brand names that differ from the legal name, or listing dates that differ by a few days. They are kept unlinked rather than guessed.
- IPO Scouter: `isc:<id>` is the CSV row number. It is stable within one dataset version, but a new version could renumber rows.
  IPO Scouter IPOs are not matched to the Ghosh IPOs. The two date ranges do not overlap, so no duplicate is expected, but this is not verified by name.
- IPO Scouter: the mainboard exchange is not recorded per row, so the listing outcome exchange is `NSE/BSE`.
- Vendor import: no fuzzy matching across vendors, no unit conversion, no derived ratios, and no check against an exchange master list.

## Deliberately not done

- No row is filled with 0 or a guess. A missing value is NULL.
- No secrets, no network access, no scraping. The IPO Scouter CSV is read from disk only.
- No writes to the product DB from tests or from this module's code. The integrator runs the product load.
- No change to `db/models.py` or `provenance.py`. The `unit` NOT NULL constraint is handled as described under deviations.

## Deviations from the brief (and why)

1. `FinancialLine.unit` is `'unknown'`, not `None`. The ORM declares the column NOT NULL, and `'unknown'` is the value the ORM comment lists for unstated units.
2. Ghosh has two Source rows, not one. The parquet's own registry describes the GMP file as unverified and grade D, and GMP must never carry a higher grade.
3. Vendor GMP is `unverified` whoever supplied it. Rule 3 of the build plan requires this for GMP.
4. `ListingOutcome.listing_price` for NSE is the opening trade, which is the listing price by exchange convention. The loader does not invent a separate value.
5. `--iposcouter` takes an optional path, defaulting to the path in the brief.
6. Ghosh `as_of` is NULL, because the dataset has no timestamp for daywise readings.
