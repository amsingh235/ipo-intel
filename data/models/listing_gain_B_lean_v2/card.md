# Model card: listing_gain_B_lean_v2

Stage **B**. Post-subscription listing-gain distribution from issue terms + final subscription.

## Gate
Stage-B lean model is served only if Brier skill for gain>0 vs climatology has CI95 lower bound > 0 AND pooled 80% interval coverage is within [0.75, 0.85].

| criterion | value | threshold | result |
|---|---|---|---|
| brier_skill_gain_gt_0_ci_low | 0.16 | > 0 | pass |
| coverage80 | 0.776 | [0.75, 0.85] | pass |

**Role: champion**

## Data
Ghosh et al. 2024 Indian IPO dataset (Hugging Face sohomghosh/Indian_IPO_datasets, CC BY-NC-SA 4.0, third_party).

## Headline walk-forward metrics
```json
{
 "coverage": {
  "0.5": 0.432,
  "0.8": 0.776,
  "0.9": 0.905
 },
 "probabilities": {
  "gain_gt_0": {
   "brier_skill": 0.247,
   "ci95": [
    0.16,
    0.332
   ],
   "ece": 0.088
  },
  "gain_gt_10": {
   "brier_skill": 0.544,
   "ci95": [
    0.456,
    0.624
   ],
   "ece": 0.041
  },
  "gain_gt_20": {
   "brier_skill": 0.573,
   "ci95": [
    0.479,
    0.649
   ],
   "ece": 0.055
  },
  "gain_gt_30": {
   "brier_skill": 0.526,
   "ci95": [
    0.433,
    0.603
   ],
   "ece": 0.07
  }
 },
 "crps": {
  "n": 294,
  "crps": 0.0837,
  "crps_climatology": 0.1365,
  "crps_skill": 0.387,
  "crps_skill_ci95": [
   0.337,
   0.427
  ]
 },
 "point": {
  "n": 294,
  "mae_median": 0.1532,
  "mae_point": 0.1516,
  "mae_gain_vs_ref": 0.0011,
  "mae_gain_vs_ref_ci95": [
   -0.0054,
   0.0073
  ]
 }
}
```

## Limitations
- Final category-wise (QIB/NII/retail) subscription is not in the training data.
- No live market feed (D1 pending): market features excluded from the served model.
- Trained on 2009-2023 listings; regime shifts after 2023 are not represented.

Research use only; not investment advice.
