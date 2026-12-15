# Model card: listing_gain_L_gmp_v2

Stage **L**. Listing-eve distribution anchored on the UNOFFICIAL grey-market premium, calibrated on its historical errors.

## Gate
Stage-L GMP distribution is served only if pooled 80% coverage on 2022-2024 is within [0.70, 0.90].

| criterion | value | threshold | result |
|---|---|---|---|
| coverage80_2022_2024 | 0.859 | [0.70, 0.90] | pass |

**Role: champion**

## Data
Investorgain GMP via Ghosh et al. 2024 (unverified, grade D); holdout: Source: IPO Scouter (iposcouter.com) — https://iposcouter.com/ipo-gmp-vs-listing-price/ (CC BY 4.0)

## Headline walk-forward metrics
```json
{
 "coverage": {
  "0.5": 0.659,
  "0.8": 0.859,
  "0.9": 0.956
 },
 "probabilities": {
  "gain_gt_0": {
   "brier_skill": 0.332,
   "ci95": [
    0.209,
    0.443
   ],
   "ece": 0.05
  },
  "gain_gt_10": {
   "brier_skill": 0.656,
   "ci95": [
    0.539,
    0.761
   ],
   "ece": 0.083
  },
  "gain_gt_20": {
   "brier_skill": 0.697,
   "ci95": [
    0.582,
    0.805
   ],
   "ece": 0.07
  },
  "gain_gt_30": {
   "brier_skill": 0.712,
   "ci95": [
    0.606,
    0.815
   ],
   "ece": 0.057
  }
 },
 "crps": {
  "n": 135,
  "crps": 0.0516,
  "crps_climatology": 0.1225,
  "crps_skill": 0.579,
  "crps_skill_ci95": [
   0.508,
   0.642
  ]
 },
 "point": {
  "n": 135,
  "mae_median": 0.0928,
  "mae_point": 0.0926
 }
}
```

## Limitations
- Historical GMP timing is not recorded upstream (assumed last quote before listing); staleness is not calibrated.
- Single tracker in history: cross-tracker dispersion cannot be calibrated yet.
- GMP is an unofficial, unregulated quote (grade D).

Research use only; not investment advice.
