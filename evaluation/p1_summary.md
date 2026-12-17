# P1 ablation summary

Baseline: `p1-baseline`. MAP is the mean AP over the needs in `evaluation/p1/metrics.csv`.
Audit neg@50 is the independent surface detector in `scripts/p1/negation_audit.py`,
not the indexed rule score; the rule detector count is shown separately.
The last column flags a MAP gain over the baseline above 0.01.

| Run | IN4 AP | Δ IN4 AP | MAP | Δ MAP | Audit neg@50 (IN4) | Desc | Reviews | Rule neg@50 | Median ms | Rerank ms | MAP gain > 0.01 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| p1-baseline | 0.2965 | +0.000 | 0.4119 | +0.000 | 20 | 17 | 15 | 19 | 3904.93 | 2.27 | no |
| p1-amenity | 0.3759 | +0.079 | 0.4318 | +0.020 | 15 | 11 | 11 | 14 | 2352.7 | 3.0 | yes |
| p1-rules-desc | 0.3882 | +0.092 | 0.4348 | +0.023 | 14 | 10 | 10 | 12 | 2262.12 | 2.78 | yes |
| p1-rules | 0.3898 | +0.093 | 0.4353 | +0.023 | 13 | 10 | 9 | 11 | 2061.53 | 2.88 | yes |
| p1-xenc | 0.3717 | +0.075 | 0.485 | +0.073 | 15 | 10 | 12 | 14 | 5428.09 | 3731.05 | yes |
| p1-all | 0.4494 | +0.153 | 0.46 | +0.048 | 13 | 9 | 9 | 10 | 5423.41 | 3630.32 | yes |
