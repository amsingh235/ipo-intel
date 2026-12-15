# Data specification: canonical vendor CSV format

This is the format a licensed data vendor's export is mapped to before `ipo_intel.ingest.import_vendor_csv` loads it.
The importer is `backend/ipo_intel/ingest/vendor.py`; this document and that file must agree. The loader is run with:

```
python scripts/load_db.py --db-url <url> --vendor <folder> --vendor-name "<Vendor>" --license-note "<licence text>"
```

## 1. Folder layout and file rules

A vendor export is a folder with these files. Only `ipos.csv` is required.

| File | Required? | Holds |
|---|---|---|
| `ipos.csv` | yes | one row per IPO (issue master) |
| `subscription.csv` | optional | subscription readings per IPO (daywise and final) |
| `listing.csv` | optional | listing-day prices per exchange |
| `gmp.csv` | optional | grey-market premium quotes (unofficial) |
| `financials.csv` | optional | restated financial lines per period |
| `anchors.csv` | optional | anchor investor allocations |

General rules:

- UTF-8 (a byte-order mark is accepted). Comma-separated. The first row is the header.
- Every canonical column listed below must appear in the header, in any order. Extra columns are ignored.
- A blank cell means "not supplied". It is stored as NULL. It is never read as 0.
- Dates are `YYYY-MM-DD` (ISO 8601 calendar date). Timestamps are ISO 8601 with a UTC offset, e.g. `2026-02-12T17:00:00+05:30`. A timestamp without an offset is rejected.
- Numbers use `.` as the decimal point and no thousands separators. `1,000` is rejected.
- Money: sizes are in **INR crore** (`*_cr`). Prices are in **₹ per share** (`*_inr`). Ratios and fractions are not accepted as inputs; the importer does not derive them.
- `vendor_ipo_id` is the vendor's own IPO identifier. It must be unique within `ipos.csv`. Child files refer to it.
- Every child row must point at an IPO that either (a) is a valid row of `ipos.csv` in the same import, or (b) already exists in the database under the same vendor (external key `vendor:<vendor_slug>:<vendor_ipo_id>`).

Row handling:

- Every row is validated. A row that fails any rule is **rejected** with a reason: file, line number (header is line 1), key, and the reasons joined by `; `.
- **Nothing invalid is inserted.** Validation runs on every file before any write.
- A rejected IPO row rejects all child rows that reference it (reason: "parent IPO row was rejected").
- A child row referencing an unknown `vendor_ipo_id` is rejected.
- Duplicate keys (see each file) are rejected after the first occurrence.
- Replacement semantics: for each IPO that has at least one valid row in a file, the vendor's existing rows of that type for that IPO are deleted and replaced. IPOs not mentioned in a file are left alone. A rejected row therefore does not delete existing data for that IPO by itself, but a valid row for that IPO in the same file does replace all of its prior rows of that type.
- The import is idempotent: running the same folder twice leaves the same row counts.

The importer returns an `ImportReport` (Pydantic): `rows_ok`, `rows_rejected`, `reasons` (one entry per rejected row), `files_read`, `files_missing`, `inserted`.

## 2. Provenance written by the importer

| Row type | `source_id` | `data_class` | Reliability |
|---|---|---|---|
| IPO, subscription, listing, financial, anchor | `vendor_<vendor_slug>` | `third_party` | B |
| GMP quotes | `vendor_<vendor_slug>_gmp` | `unverified` | D |

`vendor_slug` is the vendor name lower-cased, with runs of non-alphanumeric characters replaced by `_`, truncated to 40 characters (e.g. "Prime Data" becomes `prime_data`). The vendor name is the Source `publisher`. The `--license-note` text is stored in the Source `license` field. GMP is always `unverified` and grade D, whoever supplied it (GMP is an unofficial grey-market quote).

Financial lines are stored with `extraction_method = 'vendor_csv'` and `verification = 'unverified'`.

---

## 3. `ipos.csv`

| Column | Type | Req. | Unit / values | Rules |
|---|---|---|---|---|
| `vendor_ipo_id` | text ≤60 | yes | vendor ID | unique in file |
| `company_name` | text ≤200 | yes | | |
| `board` | text | yes | `mainboard` \| `sme` | |
| `nse_symbol` | text ≤40 | no | ticker | stored on the company |
| `isin` | text ≤12 | no | ISIN | stored on the company |
| `sector` | text ≤120 | no | | free text; not yet canonicalised |
| `industry` | text ≤120 | no | | |
| `exchanges` | text ≤40 | no | e.g. `BSE, NSE` | |
| `issue_type` | text | no | `book_built` \| `fixed_price` | |
| `status` | text | no | `drhp_filed` \| `rhp_filed` \| `upcoming` \| `open` \| `closed` \| `listed` \| `withdrawn` \| `lapsed` | If blank, derived from the dates on the import date (see §5). `listed` requires `listing_date`. |
| `drhp_filed_on` | date | no | YYYY-MM-DD | date chain, see below |
| `rhp_filed_on` | date | no | | |
| `price_band_announced_on` | date | no | | |
| `anchor_on` | date | no | | |
| `open_date` | date | no | | |
| `close_date` | date | no | | |
| `allotment_date` | date | no | | |
| `listing_date` | date | no | | |
| `price_band_low_inr` | number > 0 | no | ₹ per share | |
| `price_band_high_inr` | number > 0 | no | ₹ per share | |
| `issue_price_inr` | number > 0 | no | ₹ per share | |
| `lot_size` | integer ≥ 1 | no | shares | |
| `face_value_inr` | number ≥ 0 | no | ₹ per share | |
| `issue_size_cr` | number ≥ 0 | no | INR crore | |
| `fresh_issue_cr` | number ≥ 0 | no | INR crore | |
| `ofs_cr` | number ≥ 0 | no | INR crore | |
| `lead_managers` | text ≤2000 | no | `;`-separated list | stored as a list |
| `registrar` | text ≤200 | no | | |
| `prospectus_url` | text ≤2000 | no | | |

Validation rules:

- Date chain: the dates present must not go backwards in this order: `drhp_filed_on`, `rhp_filed_on`, `price_band_announced_on`, `anchor_on`, `open_date`, `close_date`, `allotment_date`, `listing_date`. Missing dates are skipped in the check.
- `price_band_low_inr` must not be above `price_band_high_inr`.
- `issue_price_inr` must lie within the price band when all three are present.
- If `fresh_issue_cr`, `ofs_cr` and `issue_size_cr` are all present, `fresh + ofs` must match `issue_size_cr` within 1%.
- A blank `status` must be derivable from the dates on the import date. If no dated milestone is on or before that date, the row is rejected rather than given a guessed status.

## 4. `subscription.csv`

| Column | Type | Req. | Unit / values | Rules |
|---|---|---|---|---|
| `vendor_ipo_id` | text | yes | | must resolve to an IPO (§1) |
| `as_of` | timestamp with offset | no | ISO 8601 with offset | when the reading was public |
| `issue_day` | integer 1–10 | conditional | bidding day | required when `is_final` is false; **must be blank** when `is_final` is true |
| `category` | text | yes | `qib` \| `nii` \| `bnii` \| `snii` \| `retail` \| `employee` \| `shareholder` \| `total` | |
| `times_subscribed` | number ≥ 0 | yes | times (e.g. 12.3 = 12.3×) | |
| `applications` | integer ≥ 0 | no | count of applications | |
| `is_final` | boolean | yes | `true` \| `false` (also `yes`/`no`, `1`/`0`) | |

Duplicate key: (`vendor_ipo_id`, `category`, `issue_day`, `is_final`). The first occurrence is kept.

## 5. `listing.csv`

| Column | Type | Req. | Unit / values | Rules |
|---|---|---|---|---|
| `vendor_ipo_id` | text | yes | | |
| `exchange` | text | yes | `NSE` \| `BSE` (case-insensitive) | |
| `listing_price_inr` | number ≥ 0 | no | ₹ per share | |
| `open_inr` | number ≥ 0 | no | ₹ per share | listing-day open |
| `high_inr` | number ≥ 0 | no | ₹ per share | listing-day high |
| `low_inr` | number ≥ 0 | no | ₹ per share | listing-day low |
| `close_inr` | number ≥ 0 | no | ₹ per share | day-1 close |
| `volume` | integer ≥ 0 | no | shares | |

Rules: at least one of `listing_price_inr`, `open_inr`, `close_inr` is required. `high_inr` must not be below `low_inr`. Each price supplied must lie within [`low_inr`, `high_inr`] when both are given.

Duplicate key: (`vendor_ipo_id`, `exchange`).

## 6. `gmp.csv` (unofficial; always `unverified`, grade D)

| Column | Type | Req. | Unit / values | Rules |
|---|---|---|---|---|
| `vendor_ipo_id` | text | yes | | |
| `tracker` | text ≤200 | yes | name of the grey-market tracker | required, so dispersion between trackers is kept |
| `observed_on` | date | no | | last reading date; blank = unknown |
| `timing` | text | no | `pre_open` \| `bidding` \| `post_close` \| `listing_eve` \| `unknown` | default `unknown` |
| `gmp_low_inr` | number | no | ₹ per share; **may be negative** | |
| `gmp_high_inr` | number | no | ₹ per share; **may be negative** | |
| `gmp_mid_inr` | number | conditional | ₹ per share | required unless both low and high are given (then the midpoint is computed and noted) |
| `issue_price_ref_inr` | number > 0 | no | ₹ per share | issue price the GMP is quoted against |
| `notes` | text ≤2000 | no | | |

Rules: at least one of low, high, mid is required. `gmp_low_inr` must not be above `gmp_high_inr`.

Duplicate key: (`vendor_ipo_id`, `tracker`, `observed_on`).

## 7. `financials.csv`

| Column | Type | Req. | Unit / values | Rules |
|---|---|---|---|---|
| `vendor_ipo_id` | text | yes | | |
| `period_label` | text ≤40 | yes | e.g. `FY2025`, `H1FY2026` | |
| `period_end` | date | yes | | |
| `period_months` | integer 1–12 | yes | 12 for a full year | |
| `period_index` | integer ≥ 0 | no | 0 = latest period in the offer document | |
| `consolidated` | boolean | no | | |
| `statement` | text | no | `pl` \| `bs` \| `cf` | |
| `line_item` | text | yes | see list below | |
| `value` | number | yes | as reported; may be negative | |
| `unit` | text | yes | `INR crore` \| `INR lakh` \| `INR million` \| `unknown` | use `unknown` rather than guessing |
| `page` | integer ≥ 1 | no | page of the source document | |
| `quote` | text ≤2000 | no | supporting quote | |

Known `line_item` values: `revenue`, `total_income`, `ebitda`, `pat`, `total_assets`, `net_worth`, `total_borrowing`, `reserves_surplus`, `cash_from_operations`, `receivables`, `inventory`, `cash_and_equivalents`. A new line item needs a code change; the analytics taxonomy will supersede this list.

Duplicate key: (`vendor_ipo_id`, `period_label`, `line_item`, `statement`).

## 8. `anchors.csv`

| Column | Type | Req. | Unit / values | Rules |
|---|---|---|---|---|
| `vendor_ipo_id` | text | yes | | |
| `investor` | text ≤200 | yes | investor name | |
| `investor_type` | text | no | `mutual_fund` \| `insurance` \| `fpi_long_only` \| `fpi_other` \| `aif` \| `other` | |
| `shares` | integer ≥ 0 | no | shares | |
| `amount_cr` | number ≥ 0 | no | INR crore | |
| `available_at` | date | yes | date the allocation became public | |

Rules: at least one of `shares` or `amount_cr` is required.

Duplicate key: (`vendor_ipo_id`, `investor`).

---

## 9. Mapping a vendor export to this format

- Rename columns to the canonical names above; keep only the columns you need.
- Convert sizes to INR crore (1 crore = 10 million rupees; 1 lakh = 100,000 rupees). If the vendor gives lakh or million, convert before writing, or use the `unit` column in `financials.csv` and say so.
- Convert dates to `YYYY-MM-DD` and timestamps to ISO 8601 with offset. Do not guess a timezone for naive timestamps.
- Use `unknown` or leave the cell blank when a value is not supplied. Never write 0 in its place.
- Keep the vendor's own IPO ID as `vendor_ipo_id`; do not reuse exchange symbols as IDs.
- Keep GMP rows separate from listing rows. GMP is loaded as `unverified` regardless of the vendor.

## 10. What the importer deliberately does not do

- No fuzzy matching between vendors or to the Ghosh or IPO Scouter data. Two IPOs are the same only if the vendor says so.
- No currency or unit conversion, and no derived ratios (OFS fraction, listing gain). Analytics computes those from stored values.
- No validation against an exchange master list; that needs a licensed source.
- No deletion of IPOs that are absent from a file.
