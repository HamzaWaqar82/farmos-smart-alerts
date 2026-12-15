# Evaluation summary (seed 101, chosen {'k': 6.0, 'quantile': 0.995})

| Detector | Precision | Recall | F1 | Event recall | False alerts/day | Median delay (min) |
|---|---|---|---|---|---|---|
| A. farmOS fixed rule (baseline) | 0.398 | 0.047 | 0.084 | 0.151 | 0.062 | 0.0 |
| B. Fixed rule, tightened | 0.334 | 0.16 | 0.216 | 0.486 | 0.194 | 0.0 |
| C. Seasonal baseline (AI) | 0.336 | 0.533 | 0.412 | 0.955 | 1.671 | 0.0 |
| D. Isolation Forest (AI, shadow) | 0.494 | 0.08 | 0.138 | 0.689 | 0.488 | 0.0 |
| E. Hybrid as deployed (A + confident C) | 0.318 | 0.444 | 0.37 | 0.919 | 1.58 | 0.0 |
