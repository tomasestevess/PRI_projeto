# P1 ablation summary

Baseline: `p1-baseline`. MAP is the mean AP over the needs in `evaluation/p1/metrics.csv`.
Audit neg@50 is the independent surface detector in `scripts/p1/negation_audit.py`,
not the indexed rule score; the rule detector count is shown separately.
The last column flags a MAP gain over the baseline above 0.01.

| Run | IN4 AP | Δ IN4 AP | MAP | Δ MAP | Audit neg@50 (IN4) | Desc | Reviews | Rule neg@50 | Median ms | Rerank ms | MAP gain > 0.01 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| p1-baseline | 0.3399 | +0.000 | 0.4785 | +0.000 | 20 | 17 | 15 | 19 | 32902.28 | 133.95 | no |
| p1-amenity | 0.4307 | +0.091 | 0.5012 | +0.023 | 15 | 11 | 11 | 14 | 38252.21 | 144.04 | yes |
| p1-rules-desc | 0.4581 | +0.118 | 0.5081 | +0.030 | 14 | 10 | 10 | 12 | 62596.81 | 141.57 | yes |
| p1-rules | 0.4559 | +0.116 | 0.5075 | +0.029 | 13 | 10 | 9 | 11 | 32452.35 | 80.95 | yes |
| p1-xenc | 0.4391 | +0.099 | 0.5858 | +0.107 | 15 | 10 | 12 | 14 | 73820.58 | 32695.93 | yes |
| p1-all | 0.5236 | +0.184 | 0.5403 | +0.062 | 13 | 9 | 9 | 10 | 85801.14 | 33500.83 | yes |
