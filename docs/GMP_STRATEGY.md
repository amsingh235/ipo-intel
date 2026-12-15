# Beating the grey market premium (GMP): what it knows, what we lack, how to test it

**Reproduce:**
```bash
cd backend && python -m ipo_intel.analysis.gmp_beat
```
Output goes to `data/reports/gmp_beat.json`.

## 1. What GMP is

GMP is the price in an informal, unregulated over-the-counter market where dealers and traders buy and sell IPO shares before listing.
- It is a **market price with money behind it**, so it already contains what many participants know.
- You don't beat a market price by re-deriving its information more slowly. You beat it with:
  1. information it doesn't have;
  2. the same information, earlier;
  3. better processing of information it handles badly;
  4. its structural biases.

## 2. What the data says today (walk-forward, out-of-sample)

| Test | Result | Meaning |
|---|---|---|
| E1 Bias (207 IPOs, 2020–24) | Mean error ≈ 0. Slope of actual on GMP = 1.11 (95% CI 0.95–1.28) | GMP is unbiased on average. It is too optimistic on weak issues (58% of GMP ≤ 0 listed even lower) and too pessimistic on hot ones (only 38% of GMP > 60% listed below it) |
| E2 Recalibrate GMP only (test 2022–24, n = 135) | MAE 9.8% vs. 9.3% raw (−0.5pp, CI −1.3 to +0.3) | The stretch pattern is real but too small to exploit with this little data |
| E3 Encompassing (n = 151) | λ = −0.32 (CI −0.61 to 0.00) | **Our Stage-B model adds no information beyond GMP** |
| E4 Combine GMP + model (test 2022–23, n = 91) | MAE 8.9% vs. 8.3% raw GMP. Model weight is negative | Combining doesn't help yet. The model alone is 4.4pp worse |

**Honest verdict:** with the M1 data, GMP fully *encompasses* our model. Closing the gap needs new information, not new algorithms.

## 3. What GMP traders know that M1 didn't, and where we can get it legally (D1: licensed route)

| Information | Why it moves listing price | Legal source |
|---|---|---|
| **Final category subscription** (QIB, bNII, sNII, retail) and **number of applications** | Who is really buying. Retail application count is a froth gauge | Licensed primary-market database (e.g. Prime Database); exchange bid-detail publications |
| **Allotment ratios** (basis of allotment, T+1) | Shares that hit the market on listing day. Heavy oversubscription means little supply, which means a bigger pop | Registrar basis-of-allotment documents (KFin, MUFG/Link Intime) and exchange filings |
| **HNI leverage economics** | bNII bids are often loan-funded and need a gain above the funding cost | bNII subscription multiple + money-market rates (RBI DBIE call/TREPS) |
| **Anchor book quality** | Long-only mutual funds and insurers vs. fast money | Exchange anchor-allocation filing (day before open) |
| **Market moves between close and listing** (T+1…T+3) | GMP is quoted up to listing morning; our M1 model stopped at the close | Licensed/official index and peer-stock EOD data |
| **Peer valuation gap** | Price vs. listed peers' multiples | RHP "Basis for Issue Price" + peer prices |
| **Attention / news flow** | Retail demand chases coverage | News agent (M7), counts and timing only |
| *Dealers' private order flow* | Their own clients' demand | **Not obtainable, and shouldn't be.** The GMP price itself is the legal window into it |

## 4. The plan (each step has an acceptance test)

1. **Match the information set.** Add stage **L-1** (listing morning) with every feature in §3.
   - Gate: out-of-sample MAE gap to GMP shrinks year over year.
2. **Predict GMP's error, not the listing price.** Use GMP as an input and model `actual − GMP` from the information GMP processes badly:
   - category mix;
   - allotment ratio;
   - market move since the GMP quote;
   - disagreement between GMP trackers.
   - Gate: encompassing λ > 0 with CI above 0, **and** a paired MAE gain over raw GMP with CI above 0, across at least 2 test years.
3. **Exploit known weaknesses:**
   - the stretch at the extremes (E1);
   - stale quotes (adjust by market beta × move since the quote's timestamp);
   - noisy quotes (high dispersion across trackers → lower GMP weight);
   - manipulation signatures (GMP rising while QIB demand is weak).
4. **Win where GMP has nothing to say:**
   - calibrated probabilities and intervals (GMP is a single number);
   - early-stage forecasts with valuation and anchor features vs. *early* GMP;
   - day-1 close and post-listing drift;
   - allotment-adjusted expected value per application;
   - fundamentals.
5. **Build a point-in-time GMP history from now on:** multiple trackers, timestamped, never back-filled.
   - Permissive source available: IPO Scouter's dataset (CC BY 4.0, attribution required, observation dates included; only 26 listings so far, Oct–Nov 2026).
   - Other trackers only with permission or manual entry (D5).

**Realistic expectation:**
- Consistently beating GMP's *point forecast* on listing day is unlikely.
- Matching it, being better calibrated, and flagging when GMP is likely wrong is achievable and measurable.
