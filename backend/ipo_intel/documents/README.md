# documents: document intelligence (module 3)

Ingests offer documents (DRHP/RHP/prospectus), segments them into ICDR sections, searches them, verifies quotes and
extracts offer terms and restated-financial lines deterministically (regex, no LLM). Interface: `service.py` (BUILD_PLAN 4.1).

| file | role |
|---|---|
| `service.py` | `ingest_pdf`, `ingest_text_pages`, `segment`, `get_page_text`, `search`, `section_text`, `verify_quote`, `extract_offer_terms`, `extract_financial_tables` |
| `segmenter.py`, `sections.py` | section detection: TOC parse + printed->PDF page offset vote, heading scan (ISSUE/OFFER wording, running headers), ICDR ordering via weighted longest-non-decreasing chain (swappable pairs: risk/summary, mdna/indebtedness, promoters/group companies, dividend before/after financials) |
| `verify.py`, `textutil.py` | quote check: exact, normalised (case, whitespace, hyphenation, rupee spellings, unicode quotes, table pipes), fuzzy (rapidfuzz, >=0.90 and every number in the quote must appear on the page). Order: given page, +-2 pages, whole document |
| `bm25.py` | in-process BM25 (cached per document) |
| `offer_terms.py` | price band, face value, lot size, fresh/OFS shares and crore amounts, offer size, bid dates, BRLMs, registrar, objects of the issue, promoter holding pre/post, document kind |
| `financials.py` | restated summary rows (revenue, income, PBT, PAT, assets, net worth, CFO, ...) with unit detection |
| `open_texts.py` | Ghosh mainboard text zip iterator and CLI |

Run: `python -m ipo_intel.documents.open_texts --db-url postgresql+psycopg://ipo:ipo@localhost:5432/ipo_intel_t_docs --limit 40`
(only against a test DB). Tests: `pytest tests/test_documents*.py -q`.

## Trust rules implemented
- Facts get `data_class='official'` + `verification='quote_matched'` only if `verify_quote` finds the stored quote in the stored
  pages; otherwise `unverified`. The quote is taken from the same page text, so this guards extraction artefacts, it does not prove
  the regex chose the right number (see measured accuracy below).
- Placeholders (`[●]`), illustrative examples ("assume a price band of..."), minimum-promoter-contribution percentages and
  columns whose count differs from the period headers are never emitted. Amounts stated in million/lakh are converted to crore
  (the stated unit is in the fact `note`); no unit near the table -> `amount_cr` None. Unit not detected -> `FinancialLine.unit='unknown'`.
- Re-running `extract_offer_terms` marks earlier `rules:v1` facts `superseded_by`.

## Data (data/raw, gitignored)
- `ghosh_texts/ipo_mainline_txts_extracted.zip`: `sohomghosh/Indian_IPO_datasets`, CC BY-NC-SA 4.0, 424 mainboard DRHP/RHP texts.
  Source row `ghosh_open_texts_mainline`, class third_party. Ground truth for accuracy: `data/raw/ghosh2024/ipo_mainline_final_data_v18.xlsx`
  (column `File_Rename_1st` links to the zip file).
- `ipo_prospectus_pageno/`: `scholarly360/indian_ipo_prospectus_data_with_pageno`; README states no licence (the licence field is
  empty), so it was used for local tuning/measurement only and is not ingested by any CLI. Quirk: 23 of 70 sampled docs have every page twice (page_no repeated); de-duplicated by page_no.
- IPO linking in `open_texts`: method `exact_legal_name_on_first_pages` (unique company and unique IPO row), else `ipo_id` NULL.

## Known gaps
- Section ends are page-granular (a section ending mid-page loses its tail to the next chapter); `mdna` is rarely detected (often absent or titled differently).
- Typos in headings (e.g. "OBECTS OF THE ISSUE") and image-only/OCR-garbled covers are missed. No OCR (`DocumentPage.ocr` always False).
- BRLM extraction is a name-line heuristic; objects of the issue and financial rows are best-effort and layout-sensitive; promoter holding only from sentences (not shareholding tables).
- Financial tables: multi-line labels and tables whose header dates are split across lines are skipped rather than guessed.
- The PDF path was exercised on PDFs rebuilt from extracted text, not on original SEBI PDFs.
