# Model card: listing_gain_A_baserates_v2

Stage **A**. Pre-subscription: climatology base rates + analogues (no point forecast).

## Gate
Base rates are always available (no gate); ML model gate: Stage-A model is shown only if CRPS skill vs climatology has CI95 lower bound > 0 AND Brier skill for gain>0 has CI95 lower bound > 0 (online walk-forward 2015-2023).

| criterion | value | threshold | result |
|---|---|---|---|
| crps_skill_ci_low | -0.057 | > 0 | FAIL |
| brier_skill_gain_gt_0_ci_low | -0.177 | > 0 | FAIL |

**Role: champion**

## Data
Ghosh et al. 2024 Indian IPO dataset (Hugging Face sohomghosh/Indian_IPO_datasets, CC BY-NC-SA 4.0, third_party).

## Headline walk-forward metrics
```json
{
 "model_gate_passed": false
}
```

## Limitations
- Base rates describe past IPOs; they are not a forecast for this IPO.

Research use only; not investment advice.
