"""Documents module tests. Synthetic PDF for company TEST_Acme (no real data is fabricated: all text is test-only);
regex tests use short real snippets quoted from the open Ghosh/SEBI-filed texts."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pymupdf
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from ipo_intel.db.models import Base, Document, DocumentPage, DocumentSection
from ipo_intel.documents import offer_terms, service
from ipo_intel.documents.financials import extract_tables
from ipo_intel.documents.segmenter import segment_pages
from ipo_intel.documents.verify import verify_in_pages

COMPANY = "TEST_ACME LIMITED"


def _page_texts() -> list[str]:
    filler = "The company operates in a competitive market and may face supply disruptions. " * 6
    return [
        f"RED HERRING PROSPECTUS\nDated March 1, 2024\n{COMPANY}\nPRICE BAND: Rs. 100 TO Rs. 105 PER EQUITY SHARE OF FACE VALUE OF Rs. 10 EACH\n"
        "BID/OFFER OPENS ON: Monday, March 11, 2024\nBID/OFFER CLOSES ON: Wednesday, March 13, 2024\n"
        "Bids can be made for a minimum of 142 Equity Shares and in multiples of 142 Equity Shares thereafter.",
        "TABLE OF CONTENTS\nDEFINITIONS AND ABBREVIATIONS ........ 1\nRISK FACTORS ........ 3\nTHE OFFER ........ 5\n"
        "OBJECTS OF THE OFFER ........ 6\nBASIS FOR OFFER PRICE ........ 8\nOUR BUSINESS ........ 9\nFINANCIAL INFORMATION ........ 10\n"
        "OFFER PROCEDURE ........ 12\nDECLARATION ........ 13",
        "SECTION I: GENERAL\nDEFINITIONS AND ABBREVIATIONS\nThis Red Herring Prospectus uses certain definitions.\n" + filler,
        "SECTION II: RISK FACTORS\n1. We depend on a single supplier. Loss of this supplier may adversely affect us.\n" + filler,
        "RISK FACTORS\n2. Our promoter will continue to hold approximately 61.25% of our post-Offer equity share capital.\n" + filler,
        "THE OFFER\nFresh Issue of up to 2,000,000 Equity Shares aggregating up to ₹ 500 million.\n" + filler,
        "OBJECTS OF THE OFFER\n(₹ in million)\nParticulars Amount\n1. Repayment of borrowings availed by our Company 300.00\n"
        "2. General corporate purposes 200.00\nTotal 500.00\n" + filler,
        filler + "\nThe invest-\nment decision rests with the bidder.",
        "BASIS FOR OFFER PRICE\nQualitative factors. Price/Earning ratio is shown below.\n" + filler,
        "OUR BUSINESS\nWe make test widgets.\n" + filler,
        "SECTION V: FINANCIAL INFORMATION\nRESTATED FINANCIAL INFORMATION\n(₹ in million)\nParticulars For the year ended March 31, 2024 March 31, 2023\n"
        "Revenue from operations 1,200.50 1,000.25\nTotal income 1,250.00 1,040.00\nProfit for the year 120.10 (30.00)\n",
        filler,
        "OFFER PROCEDURE\nBidders must use ASBA.\n" + filler,
        "DECLARATION\nWe hereby certify that all disclosures are true.",
    ]


@pytest.fixture()
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "settings", lambda: SimpleNamespace(documents_dir=tmp_path / "docs"))
    eng = create_engine("sqlite://", future=True)
    Base.metadata.create_all(eng)
    with sessionmaker(bind=eng, expire_on_commit=False)() as s:
        yield s


@pytest.fixture()
def pdf_path(tmp_path) -> Path:
    doc = pymupdf.open()
    for t in _page_texts():
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(40, 40, 555, 800), t, fontsize=9)
    p = tmp_path / "test_acme_rhp.pdf"
    doc.save(p)
    doc.close()
    return p


def test_pdf_page_extraction_and_dedupe(session, pdf_path, tmp_path):
    d1 = service.ingest_pdf(session, ipo_id=None, path=pdf_path, doc_type="RHP")
    assert d1.status == "parsed" and d1.n_pages == 14
    assert (tmp_path / "docs" / f"{d1.sha256}.pdf").exists()
    pages = session.scalars(select(DocumentPage).where(DocumentPage.document_id == d1.id).order_by(DocumentPage.page_no)).all()
    assert [p.page_no for p in pages] == list(range(1, 15))
    assert COMPANY in service.get_page_text(session, d1.id, 1)
    assert service.get_page_text(session, d1.id, 99) is None
    d2 = service.ingest_pdf(session, ipo_id=None, path=pdf_path, doc_type="RHP")
    assert d2.id == d1.id and session.scalar(select(Document.id).where(Document.sha256 == d1.sha256).limit(2)) == d1.id
    assert len(session.scalars(select(Document)).all()) == 1


def test_text_ingest_dedupe_and_empty(session):
    a = service.ingest_text_pages(session, ipo_id=None, pages=_page_texts(), doc_type="RHP")
    b = service.ingest_text_pages(session, ipo_id=None, pages=_page_texts(), doc_type="RHP")
    assert a.id == b.id and a.n_pages == 14
    e = service.ingest_text_pages(session, ipo_id=None, pages=[], doc_type="other")
    assert e.status.startswith("failed")


def test_segmentation_sections_and_toc_offset(session):
    spans = {s.key: s for s in segment_pages(_page_texts())}
    assert spans["risk_factors"].page_start == 4 and spans["risk_factors"].page_end == 5
    assert spans["objects_of_the_offer"].page_start == 7
    assert spans["basis_for_offer_price"].page_start == 9
    assert spans["restated_financials"].page_start == 11
    assert spans["declaration"].page_start == 14
    assert "toc" in spans["risk_factors"].signals           # printed page 3 + offset 1 = pdf page 4
    assert all(0 <= s.confidence <= 1 for s in spans.values())
    starts = [s.page_start for s in sorted(spans.values(), key=lambda s: s.page_start)]
    assert starts == sorted(starts)


def test_old_issue_wording_and_section_prefix():
    pages = ["PROSPECTUS"] + ["x"] * 3 + ["SECTION III – RISK FACTORS\nbody"] + ["y"] * 3 + ["OBJECTS OF THE ISSUE\nz"] + ["w"] * 3 + ["BASIS FOR ISSUE PRICE\nq"]
    keys = {s.key: s.page_start for s in segment_pages(pages)}
    assert keys["risk_factors"] == 5 and keys["objects_of_the_offer"] == 9 and keys["basis_for_offer_price"] == 13


def test_section_text_search_and_markers(session):
    d = service.ingest_text_pages(session, ipo_id=None, pages=_page_texts(), doc_type="RHP")
    txt, a, b = service.section_text(session, d.id, "risk_factors")
    assert (a, b) == (4, 5) and "[[page 4]]" in txt and "[[page 5]]" in txt and "single supplier" in txt
    assert service.section_text(session, d.id, "mdna") is None
    hits = service.search(session, d.id, "repayment of borrowings")
    assert hits and hits[0].page_no == 7 and "borrowings" in hits[0].snippet.lower()
    assert service.search(session, d.id, "zzzzqqqq") == []


def test_verify_quote_tiers(session):
    pages = {1: "Price Band: Rs. 30 to Rs. 36 per Equity Share of face value of ₹ 10 each", 2: "Risk of invest-\nment in the “Company” is high",
             3: "Neighbour page text about warrants"}
    assert verify_in_pages(pages, 1, "Price Band: Rs. 30 to Rs. 36").method == "exact"
    q = verify_in_pages(pages, 2, "price band: INR 30 to ₹36 per equity share")
    assert q.found and q.method == "normalized" and q.page_no == 1        # found on the other page, reported there
    q = verify_in_pages(pages, 1, 'investment in the "Company" is high')
    assert q.found and q.page_no == 2
    q = verify_in_pages(pages, 1, "price band rs 30 to rs 36 per equitty share of face value")
    assert q.found and q.method == "fuzzy" and q.score >= 0.9
    assert not verify_in_pages(pages, 1, "Price Band: Rs. 30 to Rs. 38").found           # a changed figure never verifies
    assert not verify_in_pages(pages, 1, "completely unrelated sentence about shipping").found
    assert not verify_in_pages(pages, 1, "").found


def test_verify_quote_service(session):
    d = service.ingest_text_pages(session, ipo_id=None, pages=_page_texts(), doc_type="RHP")
    assert service.verify_quote(session, d.id, 1, "PRICE BAND: Rs. 100 TO Rs. 105").found
    assert not service.verify_quote(session, d.id, 1, "PRICE BAND: Rs. 100 TO Rs. 150").found


def test_offer_terms_pipeline(session):
    d = service.ingest_text_pages(session, ipo_id=None, pages=_page_texts(), doc_type="RHP")
    facts = {f.field: f for f in service.extract_offer_terms(session, d.id) if f.field != "object_of_issue"}
    assert facts["price_band"].value == {"low": 100.0, "high": 105.0} and facts["price_band"].page == 1
    assert facts["face_value"].value == 10.0 and facts["lot_size"].value == 142
    assert facts["bid_open_date"].value == "2024-03-11" and facts["bid_close_date"].value == "2024-03-13"
    assert facts["fresh_issue_cr"].value == 50.0 and facts["promoter_holding_post_pct"].value == 61.25
    assert facts["document_kind"].value == "RHP"
    for f in facts.values():
        assert f.verification == "quote_matched" and f.data_class == "official" and f.extracted_by == "rules:v1" and f.quote
    objs = [f for f in session.scalars(select(type(facts["price_band"])).where(type(facts["price_band"]).field == "object_of_issue"))]
    assert {o.value["purpose"] for o in objs} == {"Repayment of borrowings availed by our Company", "General corporate purposes"}
    assert sorted(o.value["amount_cr"] for o in objs) == [20.0, 30.0]
    again = service.extract_offer_terms(session, d.id)               # re-run supersedes the old rows
    assert again and session.scalar(select(type(facts["price_band"]).id).where(type(facts["price_band"]).superseded_by.is_not(None)).limit(1))


@pytest.mark.parametrize("snippet,expected", [
    ("PRICE BAND: RS. 30 TO RS. 36 PER EQUITY SHARE OF FACE VALUE OF RS. 10 EACH. THE FLOOR PRICE IS 3 TIMES", (30.0, 36.0)),
    ("PRICE BAND: ` 61/- TO ` 65/- PER EQUITY SHARE OF FACE VALUE OF ` 10 EACH.", (61.0, 65.0)),
    ("The price band ranging from the Floor Price of ₹ 1,026 per Equity Share to the Cap Price of ₹ 1,080 per Equity Share", (1026.0, 1080.0)),
    ("Price band of a minimum price of ₹695 per Equity Share (Floor Price) and the maximum price of ₹720 per Equity Share", (695.0, 720.0)),
])
def test_price_band_real_snippets(snippet, expected):
    hits = [h for h in offer_terms.extract_terms([snippet]) if h.field == "price_band"]
    assert hits and (hits[0].value["low"], hits[0].value["high"]) == expected


def test_price_band_placeholders_and_examples_not_extracted():
    assert not [h for h in offer_terms.extract_terms(["PRICE BAND: RS. [●] TO RS. [●] PER EQUITY SHARE OF FACE VALUE RS. 10 EACH"]) if h.field == "price_band"]
    ex = "For instance, assume a price band of Rs. 20 to Rs. 24 per share, issue size of Rs. 200 million"
    assert not [h for h in offer_terms.extract_terms([ex]) if h.field == "price_band"]


def test_lot_and_fresh_ofs_real_snippets():
    lot = ["Application Form or the ASBA Form, as the context requires Bid Lot 78 Equity Shares and in multiples of 78 Equity Shares thereafter"]
    assert [h.value for h in offer_terms.extract_terms(lot) if h.field == "lot_size"] == [78]
    t = ["(“OFFER”) COMPRISING A FRESH ISSUE OF 38,157,894 EQUITY SHARES AGGREGATING TO `7,250 MILLION (“FRESH ISSUE”) AND AN OFFER FOR SALE OF "
         "13,428,251 EQUITY SHARES BY OUR PROMOTER AGGREGATING TO `2,550 MILLION"]
    v = {h.field: h.value for h in offer_terms.extract_terms(t)}
    assert v["fresh_issue_shares"] == 38157894 and v["fresh_issue_cr"] == 725.0 and v["ofs_shares"] == 13428251 and v["ofs_cr"] == 255.0


def test_promoter_holding_excludes_minimum_contribution():
    t = ["Promoters have given consent to include such number of Equity Shares held by them as constitute 20% of the post-Offer paid-up Equity Share capital for lock-in."]
    assert not [h for h in offer_terms.extract_terms(t) if h.field.startswith("promoter_holding")]
    t2 = ["Promoter and members of our Promoter Group will continue to hold approximately 33.06% of our post-Offer Equity Share capital"]
    assert [h.value for h in offer_terms.extract_terms(t2) if h.field == "promoter_holding_post_pct"] == [33.06]


def test_financial_tables_units_and_no_guessing(session):
    d = service.ingest_text_pages(session, ipo_id=None, pages=_page_texts(), doc_type="RHP")
    lines = service.extract_financial_tables(session, d.id)
    by = {(l.line_item, l.period_index): l for l in lines}
    assert by[("revenue_from_operations", 0)].value == 1200.50 and by[("revenue_from_operations", 0)].unit == "INR million"
    assert by[("pat", 1)].value == -30.0 and by[("pat", 0)].period_label == "FY2024"
    assert all(l.verification == "quote_matched" and l.quote and l.page == 11 for l in lines)
    # column count != header count -> row skipped, never padded
    pages = ["x", "(₹ in million)\nParticulars March 31, 2024 March 31, 2023 March 31, 2022\nTotal income 1,250.00 1,040.00\n"]
    hits, stats = extract_tables(pages, segment_pages(["x"]) and [])  # no sections -> nothing scanned
    assert hits == []
    from ipo_intel.documents.types import SectionSpan
    hits, stats = extract_tables(pages, [SectionSpan(key="restated_financials", title="t", page_start=2, page_end=2, confidence=1)])
    assert hits == [] and stats["skipped_column_mismatch"] == 1
    unitless = ["Particulars March 31, 2024 March 31, 2023\nTotal assets 10.00 9.00"]
    hits, _ = extract_tables(unitless, [SectionSpan(key="restated_financials", title="t", page_start=1, page_end=1, confidence=1)])
    assert hits and {h.unit for h in hits} == {"unknown"}


def test_open_texts_page_flattening():
    from ipo_intel.documents.open_texts import pages_from_json
    raw = {"Page_1": [["B text \n"], [[9.0, "Times"]]], "Page_0": [["A line \n", "image", "table"], [[9.96, "Times-Bold"]], [], ["A line \n"]]}
    assert pages_from_json(raw) == ["A line", "B text"]


def test_truncated_pdf_is_refused(tmp_path):
    """A cut-off download keeps the page tree but loses page contents: it must be refused, not half-ingested."""
    import pymupdf
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from ipo_intel.db.models import Base
    from ipo_intel.documents import service
    p = tmp_path / "cut.pdf"
    d = pymupdf.open()
    for i in range(10):
        pg = d.new_page()
        if i < 4:                       # 6 of 10 pages keep no content stream, as in a truncated file
            pg.insert_text((72, 72), f"TEST_page {i} RISK FACTORS text")
    d.save(p)
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        doc = service.ingest_pdf(s, ipo_id=None, path=p, doc_type="RHP")
        assert doc.status == "failed:truncated_pdf" and doc.n_pages == 10


def test_vertical_table_fallback_reads_one_cell_per_line_layout():
    """PyMuPDF often yields one cell per line; rows must map to the right statement and period length."""
    from ipo_intel.analytics.taxonomy import LINE_ITEMS, canonical_line_item
    from ipo_intel.documents.vertical_tables import extract
    pl = ("SUMMARY OF RESTATED CONSOLIDATED STATEMENT OF PROFIT AND LOSS\n(in ₹ million, except as otherwise stated)\n"
          "Particulars\nThree month\nperiod ended\nJune 30, 2026\nFiscal ended\nMarch 31,\n2026\nFiscal ended\nMarch 31,\n2025\n"
          "Revenue from operations\n30,137.26\n87,087.90\n89,064.95\n"
          "Restated profit before tax (V - VI = VII)\n2,123.32\n7,174.18\n5,933.69\n"
          "Restated profit for the period/year (VII + VIII = IX)\n1,582.31\n5,345.07\n4,379.43\n")
    cf = ("SUMMARY OF RESTATED CONSOLIDATED STATEMENT OF CASH FLOWS\n(in ₹ million)\nThree month\nperiod ended\nJune 30, 2026\n"
          "Fiscal ended\nMarch 31,\n2026\nFiscal ended\nMarch 31,\n2025\nInventories\n116.27\n(613.21)\n48.69\n"
          "Net cash inflow from operating activities (A)\n6,071.22\n3,011.53\n4,820.55\n")
    hits = extract([pl, cf], (1, 2), canonical_line_item, lambda it: LINE_ITEMS.get(it, ("?",))[0])
    got = {(h.statement, canonical_line_item(h.line_item), h.period_index, h.period_months): h.value for h in hits}
    assert got[("pl", "revenue_from_operations", 1, 12)] == 87087.90      # FY26 column
    assert got[("pl", "revenue_from_operations", 2, 12)] == 89064.95      # FY25 column
    assert got[("pl", "pbt", 1, 12)] == 7174.18 and got[("pl", "pat", 1, 12)] == 5345.07
    assert got[("pl", "revenue_from_operations", 0, 3)] == 30137.26       # stub period labelled 3 months
    assert got[("cf", "cfo", 1, 12)] == 3011.53
    assert not any(k[1] == "inventories" for k in got)                     # a cash-flow movement is not a balance
    assert all(h.unit == "million" for h in hits)


def test_vertical_table_note_column_stacked_headers_and_wrapped_labels():
    """Annexure layout: title carries the stub period, headers are stacked (all keywords, then all dates), a Note
    column precedes the values, labels wrap over lines, '&' and '31st March 2026' wording, '(All amounts in Rs. Lakhs)'."""
    from ipo_intel.analytics.taxonomy import LINE_ITEMS, canonical_line_item, unit_factor_to_crore
    from ipo_intel.documents.vertical_tables import extract
    stm = lambda it: LINE_ITEMS.get(it, ("?",))[0]
    pl = ("X LIMITED\nRESTATED CONSOLIDATED STATEMENT OF PROFIT & LOSS FOR THE PERIOD ENDED 30TH JUNE 2026\n"
          "(All amounts in Rs. Lakhs unless otherwise stated)\nPARTICULARS\nNOTE\nFOR THE\nFOR THE\nFOR THE\nNO.\n"
          "PERIOD ENDED\nYEAR ENDED\nYEAR ENDED\n30th June 2026\n31st March 2026\n31st March 2025\n"
          "Revenue from Operations\n31\n2,750.26\n11,756.38\n32,581.96\n"
          "Current Income Tax\n75.24\n371.97\n1,314.47\n"
          "Depreciation and Amortization\nExpenses\n90.93\n408.65\n607.86\n"
          "RESTATED PROFIT BEFORE TAX\n432.54\n2,044.23\n6,535.93\n"
          "RESTATED PROFIT/(LOSS) FOR THE\nPERIOD\n332.98\n1,573.92\n5,191.53\n")
    bs = ("RESTATED CONSOLIDATED STATEMENT OF ASSETS AND LIABILITIES\n(Amount in ₹ million, unless otherwise stated)\n"
          "Particulars\nAs at June 30,\n2026\nAs at\n2026\n2025\nTotal assets (A)+(B)\n10,559.50\n9,803.11\n5,800.41\n"
          "Total equity attributable to shareholders of the\nGroup\n5,964.98\n5,189.63\n3,185.63\n"
          "(i) Borrowings\n732.30\n730.81\n559.96\n")
    hits = extract([pl, bs], (1, 2), canonical_line_item, stm)
    got = {(h.statement, canonical_line_item(h.line_item), h.period_index): h for h in hits}
    rev = got[("pl", "revenue_from_operations", 1)]
    assert rev.value == 11756.38 and rev.period_months == 12 and str(rev.period_end) == "2026-03-31" and rev.unit == "lakh"
    assert rev.quote == "Revenue from Operations 31 2,750.26 11,756.38 32,581.96"        # the Note ref is not a value
    assert got[("pl", "revenue_from_operations", 0)].value == 2750.26 and got[("pl", "revenue_from_operations", 0)].period_months == 3
    assert got[("pl", "pat", 2)].value == 5191.53 and got[("pl", "pbt", 1)].value == 2044.23
    assert got[("pl", "depreciation", 1)].value == 408.65                                  # wrapped label
    assert ("pl", "tax", 1) not in got                                                      # 'Current Income Tax' is not total tax
    assert unit_factor_to_crore(rev.unit) == 0.01
    assert got[("bs", "total_assets", 1)].value == 9803.11 and got[("bs", "total_assets", 1)].period_months is None
    assert got[("bs", "net_worth", 2)].value == 3185.63 and got[("bs", "net_worth", 0)].unit == "million"
    assert not any(k[1] == "total_borrowings" for k in got)                                 # half of the debt is not total debt


def test_vertical_table_bare_fiscal_year_headers_pl_and_cashflow():
    """Summary layout whose column headers say 'Fiscal 2026' (no 'ended') after a 'Six months period ended <date>'
    column: the P&L and cash-flow statements must be read, not only the balance sheet."""
    from ipo_intel.analytics.taxonomy import LINE_ITEMS, canonical_line_item
    from ipo_intel.documents.vertical_tables import extract
    stm = lambda it: LINE_ITEMS.get(it, ("?",))[0]
    pl = ("SUMMARY OF RESTATED STATEMENT OF PROFIT AND LOSS\n(₹ in million, except where stated otherwise)\nParticulars\n"
          "Six months\nperiod ended\nSeptember 30,\n2026\nFiscal 2026\nFiscal 2025\nFiscal 2024\n"
          "Revenue from Operations\n6,468.44\n6,147.69\n6,304.24\n4,877.51\n"
          "Profit/(Loss) Before Tax\n593.81\n402.46\n398.37\n323.06\n"
          "Profit/(Loss) for the Period\n442.30\n289.29\n297.72\n267.40\n")
    cf = ("SUMMARY OF RESTATED STATEMENT OF CASH FLOW\n(₹ in million, unless otherwise stated)\nParticulars\n"
          "Six months\nperiod ended\nSeptember 30,\n2026\nFiscal 2026\nFiscal 2025\nFiscal 2024\n"
          "Net Cash Flow from Operating Activities\n(120.50)\n80.10\n95.20\n60.00\n")
    hits = extract([pl, cf], (1, 2), canonical_line_item, stm)
    got = {(h.statement, canonical_line_item(h.line_item), h.period_index): h for h in hits}
    assert got[("pl", "revenue_from_operations", 0)].period_months == 6
    assert got[("pl", "revenue_from_operations", 1)].value == 6147.69 and got[("pl", "revenue_from_operations", 1)].period_months == 12
    assert got[("pl", "pbt", 3)].value == 323.06 and got[("pl", "pat", 2)].value == 297.72
    assert got[("pl", "pat", 1)].unit == "million" and got[("pl", "pat", 1)].page == 1
    assert got[("cf", "cfo", 0)].value == -120.50 and got[("cf", "cfo", 3)].page == 2


def test_vertical_table_serial_numbers_trailing_title_and_cash_flow_capex():
    """Statements whose rows carry roman serials ('I. Revenue from Operations', 'XI. Profit (after tax) for the Year'),
    whose heading is laid out AFTER the rows (so the page must not inherit the balance sheet above it), with a Notes
    column and 'March , 2026' headers (stray space before the comma)."""
    from ipo_intel.analytics.taxonomy import LINE_ITEMS, canonical_line_item
    from ipo_intel.documents.vertical_tables import extract
    stm = lambda it: LINE_ITEMS.get(it, ("?",))[0]
    bs = ("Annexure I - Restated Consolidated Statement of Assets and Liabilities\n(All amounts in ₹ Lakhs, except as otherwise stated )\n"
          "As at\nAs at\n31st March, 2026\n31st March, 2025\nTOTAL ASSETS\n63,725.00\n41,087.84\n")
    pl = ("(All amounts in ₹ Lakhs, except as otherwise stated )\nNotes\nFor the year ended 31st\nMarch , 2026\n"
          "For the year ended 31st\nMarch , 2025\n"
          "I. Revenue from operations\n27\n1,34,614.73\n1,35,944.79\nII. Other income\n28\n2,947.32\n1,126.45\n"
          "III. Total Income(I+II)\n1,37,562.05\n1,37,071.24\n"
          "VII. Profit before (Extraordinary Items & TaxV-VI)\n4,209.55\n5,736.01\n"
          "IX. Profit Before Taxes (VII-VIII)\n4,209.55\n5,736.01\nX. Total Tax Expense\n974.44\n1,459.90\n"
          "XI. Profit (after tax) for the Year\n3,235.11\n4,276.11\n"
          "Shriram Foods Limited\nAnnexure II : Restated Consolidated Statement of Profit and Loss\nParticulars\n")
    cf = ("Annexure III : Restated consolidated Statement of Cash Flow\n(All amounts in ₹ Lakhs, except as otherwise stated )\n"
          "For the year ended 31st\nMarch , 2026\nFor the year ended 31st\nMarch , 2025\n"
          "Net Cash flow from Operating activities (A)\n8,868.17\n(15,534.22)\n"
          "Purchase of Fixed Assets\n(157.17)\n(20.12)\n")
    hits = extract([bs, pl, cf], (1, 3), canonical_line_item, stm)
    got = {(h.statement, canonical_line_item(h.line_item), h.period_index): h for h in hits}
    for item in ("revenue_from_operations", "other_income", "total_income", "pbt", "tax", "pat"):
        assert ("pl", item, 0) in got and ("pl", item, 1) in got, item
    rev = got[("pl", "revenue_from_operations", 0)]
    assert rev.value == 134614.73 and rev.unit == "lakh" and rev.page == 2 and rev.period_months == 12 and rev.consolidated is True
    assert rev.period_end.isoformat() == "2026-03-31"
    assert got[("pl", "pbt", 1)].line_item.startswith("Profit Before Taxes") and got[("pl", "pbt", 1)].value == 5736.01
    assert got[("pl", "pat", 0)].value == 3235.11 and got[("pl", "pat", 1)].value == 4276.11
    assert got[("cf", "cfo", 0)].value == 8868.17 and got[("cf", "capex", 1)].value == -20.12 and got[("cf", "capex", 0)].page == 3
    assert got[("bs", "total_assets", 0)].value == 63725.0


def _stub_pages(stub_hdr, fy_def=True):
    pl = ("RESTATED STATEMENT OF PROFIT AND LOSS\n(Amount in ₹ lakhs, unless otherwise stated)\nParticulars\n"
          + stub_hdr + "\nFiscal 2026\nFiscal 2025\nFiscal 2024\n"
          "I. Revenue from Operations\n50,722.35\n1,34,614.73\n1,35,944.79\n66,604.88\n")
    cf = ("RESTATED STATEMENT OF CASH FLOWS\n(Amount in ₹ lakhs, unless otherwise stated)\nParticulars\n"
          + stub_hdr + "\nFiscal 2026\nFiscal 2025\nFiscal 2024\n"
          "Net Cash Flow from Operating Activities\n(120.50)\n80.10\n95.20\n60.00\n")
    defn = ["“Fiscal” or “Financial Year”\nThe period of 12 months commencing on April 1 of the immediately preceding "
            "calendar year and ending on March 31 of that particular calendar year\n"] if fy_def else ["Definitions\n"]
    return defn + [pl, cf]


def test_stub_period_ended_months_inferred_from_fiscal_year_end():
    from ipo_intel.analytics.taxonomy import LINE_ITEMS, canonical_line_item
    from ipo_intel.documents.vertical_tables import extract
    stm = lambda it: LINE_ITEMS.get(it, ("?",))[0]
    for hdr, months in (("For the period ended\nJune 30, 2026", 3), ("For the period ended\nSeptember 30, 2026", 6),
                        ("For the period ended\nDecember 31, 2026", 9)):
        hits = extract(_stub_pages(hdr), (1, 3), canonical_line_item, stm)
        assert {(h.statement, h.period_index): h.period_months for h in hits if h.period_index == 0} == {("pl", 0): months, ("cf", 0): months}
        assert {h.period_months for h in hits if h.period_index > 0} == {12}
    # no stated fiscal year-end anywhere: months stay unknown (never guessed)
    hits = extract(_stub_pages("For the period ended\nJune 30, 2026", fy_def=False), (1, 3), canonical_line_item, stm)
    assert [h.period_months for h in hits if h.period_index == 0] == [None, None]
    # stub ending on the fiscal year-end itself (12) or mid-month: not inferred
    for hdr in ("For the period ended\nMarch 31, 2026", "For the period ended\nJune 15, 2026"):
        hits = extract(_stub_pages(hdr), (1, 3), canonical_line_item, stm)
        assert [h.period_months for h in hits if h.period_index == 0] == [None, None]


def test_stub_months_inferred_from_dated_annual_columns():
    from ipo_intel.documents.vertical_tables import _periods
    cols = _periods("Period ended June 30, 2026 Year ended March 31, 2026 Year ended March 31, 2025")
    assert [c[2] for c in cols] == [3, 12, 12]


def test_stub_months_not_inferred_for_balance_sheet_columns():
    from ipo_intel.analytics.taxonomy import LINE_ITEMS, canonical_line_item
    from ipo_intel.documents.vertical_tables import extract
    stm = lambda it: LINE_ITEMS.get(it, ("?",))[0]
    bs = ("RESTATED STATEMENT OF ASSETS AND LIABILITIES\n(Amount in ₹ lakhs, unless otherwise stated)\nParticulars\n"
          "For the period ended\nJune 30, 2026\nFiscal 2026\nFiscal 2025\nFiscal 2024\nTotal Current Liabilities\n59,047.89\n41,498.69\n23,878.90\n3,148.55\n")
    pages = _stub_pages("For the period ended\nJune 30, 2026") + [bs]
    hits = [h for h in extract(pages, (1, 4), canonical_line_item, stm) if h.statement == "bs"]
    assert hits and all(h.period_months in (None, 12) for h in hits) and hits[0].period_months is None


def test_vertical_table_bare_numeric_date_headers_and_note_mention():
    """SME layout: 'ANNEXURE' statements headed by dd.mm.yyyy alone, 'As At' / 'For the period/year ended' printed
    after the rows; a later note whose row label mentions a statement is not a statement."""
    from ipo_intel.analytics.taxonomy import LINE_ITEMS, canonical_line_item
    from ipo_intel.documents.vertical_tables import extract
    stm = lambda it: LINE_ITEMS.get(it, ("?",))[0]
    dates = "30.06.2026\n31.03.2026\n31.03.2025\n"
    bs = ("ANNEXURE – I: RESTATED CONSOLIDATED STATEMENT OF ASSETS AND LIABILITIES\n(Rs. in Lakhs)\n" + dates +
          "Total Assets\n4,289.62\n3,957.55\n3,546.19\nTotal Equity\n2,234.11\n2,119.26\n1,537.03\nParticulars\nAs At\n")
    pl = ("ANNEXURE – II: RESTATED CONSOLIDATED STATEMENT OF PROFIT AND LOSS\n(Rs. in Lakhs)\n" + dates +
          "Revenue from operations (net)\n27\n1,604.73\n9,178.14\n6,219.53\nFor the period/year ended\n")
    cf = ("ANNEXURE - III: RESTATED CONSOLIDATED STATEMENT OF CASH FLOWS\n(Rs. in Lakhs)\n" + dates +
          "Net cash flows from/(used in) operating activities (A)\n(222.15)\n368.28\n(186.32)\n"
          "Purchase of property, plant and equipment and intangible assets\n(38.97)\n(67.41)\n(366.77)\n"
          "For the period/year ended\n")
    note = ("Income Tax\n(Rs. In Lakhs)\nTax liabilities recognized in Statement of Profit and Loss\n" + dates +
            "Income tax expense\n33.81\n202.70\n63.89\n")
    hits = extract([bs, pl, cf, note], (1, 4), canonical_line_item, stm)
    assert {h.page for h in hits} == {1, 2, 3} and {h.unit for h in hits} == {"lakh"}
    got = {(canonical_line_item(h.line_item), h.period_index): (h.value, h.period_months) for h in hits}
    assert got[("revenue_from_operations", 0)] == (1604.73, 3) and got[("revenue_from_operations", 1)] == (9178.14, 12)
    assert got[("cfo", 0)] == (-222.15, 3) and got[("capex", 2)] == (-366.77, 12)
    assert got[("total_assets", 0)] == (4289.62, None) and got[("net_worth", 2)] == (1537.03, None)
    # no 'period/year ended' anywhere on the page: dates are kept, lengths are not guessed
    hits = extract([pl.replace("For the period/year ended\n", "")], (1, 1), canonical_line_item, stm)
    assert [h.period_months for h in hits] == [None, None, None]
