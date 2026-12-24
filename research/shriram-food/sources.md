# Shriram Food Industry Limited — sources (ipo_id 456, run 18)

Page numbers are PDF page numbers of `.run/docs/shriram-food.pdf` (480 pp, 24,553,558 bytes = Content-Length, `%%EOF` present). Document id 13.

## Documents
- SEBI filing page: https://www.sebi.gov.in/filings/public-issues/dec-2026/shriram-food-industry-limited-red-herring-prospectus_106436.html
- Full RHP (dated Dec 19, 2026): https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/1798007452585.pdf (from the page's iframe `file=` URL)
- Abridged prospectus (given, not fetched): https://www.sebi.gov.in/sebi_data/commondocs/dec-2026/Shriram%20Food%20Industry%20Limited%20%20-%20AP_p.pdf

## From the RHP (page + verbatim quote)
- Board mainboard (p3): "proposed to be listed on BSE Limited (“BSE”) and the National Stock Exchange of India Limited (“NSE”, together with BSE, the “Stock Exchanges”)"; p1 "100% Book Built Offer". No SME/Emerge reference.
- Bid dates (p1): "Monday, December 28, 2026" / "Wednesday, December 30, 2026"
- Sector Consumer Non-Durables (p199, Our Business): "primarily engaged in the export of rice to international markets" and "our primary business revenue driver is export trading of rice". Judgement call: could also be read as Distribution Services given the trading share; milling/processing facilities were the tie-break.
- pre_issue_shares 8,40,00,070 (p100): "8,40,00,070 Equity Shares of ₹10/- each"
- Fresh issue share count (p100): "Fresh Issue of up to 2,12,00,000 Equity Shares of face value of". post_issue_shares = 8,40,00,070 + 2,12,00,000 = 10,52,00,070 is DERIVED and a maximum ("up to"); RHP post-Offer capital is "[●]".
- face_value (p100): "Equity Shares of ₹10/- each"
- promoter_holding_pre 93.45 (p109): "Total (A + B + C + D+E) 7,84,97,965 93.45%" (Promoters only; promoter group is extra).
- promoter_holding_post: RHP shows "[●]" -> left null.
- OFS share count (p100): "Offer for Sale of up to 52,00,000 Equity Shares"; lead manager Choice Capital Advisors Private Limited; registrar MUFG Intime India Private Limited (p1-3).

## From search snippets only (NOT in the RHP, whose ₹ amounts and price band are "[●]")
- price band ₹52–57, lot 260, issue ₹150.43 cr, fresh ₹120.79 cr, OFS ₹29.64 cr. Stored as unverified manual data. Fresh+OFS = 150.43.
- Listing date left null: snippets conflict (1 vs 4 Jan 2027).

## Known problem
- Upload `financial_extract` failed: `StringDataRightTruncation` — `financial_line.line_item` is varchar(60) and a cash-flow line item is longer. 0 financial lines stored; ratios/valuation skipped. Parser not changed.
