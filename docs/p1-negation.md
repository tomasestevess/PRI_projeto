# P1: elevator negation and reranking

P1 keeps setup 2's Solr query as candidate retrieval, then compares the baseline, the amenity signal, rule-based
polarity, and an optional cross-encoder. The amenity and rule variants rerank the retrieved top 1,000 in Python;
they do not change the setup 2 query. With `--amenity-mode filter` the non-elevator listings are removed for
elevator-related queries only. Listings outside Solr's candidate set cannot be introduced by P1.

## 1. Index elevator signals

`scripts/solr/solr_index.py` stores four listing-level fields in setup 2:

- `has_elevator`: whether the amenities list contains an elevator amenity (`Elevator`/`Elevador`);
- `elevator_desc_score`: polarity evidence in the description;
- `elevator_review_score`: polarity evidence in the English/translated reviews kept by setup 2;
- `elevator_score`: `0.6 * elevator_desc_score + 0.4 * elevator_review_score`, but a negative review score wins over a
  positive description (the newest review says the elevator is broken/absent, so the combined score is not allowed to
  stay positive).

The rule scorer (`scripts/p1/elevator_scoring.py`) looks for `elevator`, `lift`, `ascensor`/`ascensores` or
`elevador`/`elevadores` and checks negation cues in a local window around the mention (up to 5 words before and
7 words after, stopping at a comma/semicolon or at a contrast/conjunction that introduces another subject). This
avoids pulling a negation from another clause ("the elevator is fine, but the wifi was not working"). It covers
English and Portuguese descriptions, negated negative states ("not broken", "não está avariado"), pseudo-negation
such as "no problem with the lift", and resolution cues such as "the host fixed it". A resolution cue only
neutralises a negative mention when it is near and refers back to the elevator (the elevator/lift word or an
anaphor such as `it`/`them`) without a competing noun, and a cue preceded by a negator ("never repaired") does not
resolve anything. A resolved negative is neutral (0), not positive.

Reviews use **recency precedence** (`docs/relevance-criteria.md`, IN4): when reviews disagree, the newest review that
mentions an elevator determines the review score. Older mentions do not dilute it, and a newest review without any
elevator mention is ignored. Dated review dicts from the processed documents are passed to `score_listing`; if no
review carries a date, the mentioning reviews are averaged. Scores use one unit of smoothing toward zero and no
mention is zero.

The rules are deliberately simple and should be checked against a manually inspected sample before interpreting
metrics. Reindexing setup 2 is required after changing scoring or fields. The unit tests run without Solr:

```bash
make p1-test
# or: python scripts/p1/test_p1.py
```

Build the processed documents and start/reindex setup 2 before running P1:

```bash
make process
python scripts/solr/solr_index.py --setup configs/setup2.json --reset
```

The normal `make index` target also rebuilds setup 1.

## 2. Generate variants

Ranking uses bounded rank fusion instead of per-query min-max normalisation. The setup 2 lexical rank is converted
to `(k + 1) / (k + rank)` in `(0, 1]` (`--fusion-k`, default 60), the amenity and rule scores are bounded absolute
signals (`+1/0` and `[-1, 1]`) added with their weights, and the cross-encoder contributes a bounded reciprocal-rank
score only inside its `--xenc-depth` candidates. Weights therefore have a stable meaning across queries.

Each command runs IN1-IN4 from `scripts/queries/` and writes one TREC run. The defaults (`0.15` amenity weight,
`0.20` rules weight, `0.20` cross-encoder weight, `--description-weight 0.60`) are starting values, not tuned
findings. Select weights using development queries other than IN4, record them, then keep them unchanged for
evaluation. `--amenity-mode boost` (default) adds the amenity signal; `--amenity-mode filter` is the hard-filter
reference and applies only to elevator-related queries.

```bash
make p1                      # p1-test + baseline, amenity, rules-desc, rules
make p1-xenc                 # xenc and all (needs optional dependency)
```

Manual equivalent:

```bash
python scripts/p1/p1_experiment.py --variant baseline
python scripts/p1/p1_experiment.py --variant amenity
python scripts/p1/p1_experiment.py --variant amenity --amenity-mode filter
python scripts/p1/p1_experiment.py --variant rules-desc
python scripts/p1/p1_experiment.py --variant rules
```

For cross-encoder variants, install the optional dependency and run:

```bash
python -m pip install -r scripts/requirements-p1.txt
python scripts/p1/p1_experiment.py --variant xenc
python scripts/p1/p1_experiment.py --variant all
```

The default model is `cross-encoder/ms-marco-MiniLM-L-6-v2`. The first run may download it. Model loading is not
included in per-query latency; the script records Solr, reranking, and total query time per need in
`evaluation/p1_latency.csv` and prints the run's median total latency. The cross-encoder input has separate budgets
for amenities (220 chars), description (700) and reviews (700): query/elevator sentences and matching amenities and
reviews come first, so reviews are not truncated by a long description. Each query requests 10 review/POI children
by default (`--children`), and the listing's selected reviews are ordered by query/elevator match and then date.

The top-50 negation counts in `evaluation/p1_top50_signals.csv` use an **independent surface audit**
(`scripts/p1/negation_audit.py`), not the indexed rule score being evaluated. It reports the audit counts for
description, reviews and either, plus the rule detector count for comparison. The audit is a proxy, not ground
truth; check the contrast by hand. Weights and candidate depth can be set on the command line; for example:

```bash
python scripts/p1/p1_experiment.py --variant all --amenity-weight 0.15 --rules-weight 0.20 \
  --description-weight 0.60 --xenc-weight 0.20 --xenc-depth 100 --fusion-k 60
```

To run a single development query, pass `--query scripts/queries/in1.setup2.json`. The description share applies to
the combined rule signal; its default `0.60` matches the indexed `elevator_score`, and the same negative-review
precedence is applied when reranking with descriptions and reviews. Rerunning a variant replaces its previous rows
in the latency and signal CSVs.

## 3. Judge and evaluate

Add P1 top-50 results to the existing pool while keeping earlier judgements:

```bash
make p1-pool
# or: python scripts/evaluation/make_pool.py --runs runs/setup1.run runs/setup2.run \
#       --extra-runs "runs/p1-*.run" --keep evaluation/pool.csv
```

Judge any newly added listings with the existing `make judge RATER=A` workflow, then update qrels with `make qrels`.
Evaluate setup 2 and the P1 runs together on the same qrels and build the ablation summary:

```bash
make p1-evaluate
# or: python scripts/evaluation/evaluate.py --qrels evaluation/qrels.txt \
#       --runs runs/p1-baseline.run runs/p1-amenity.run \
#         runs/p1-rules-desc.run runs/p1-rules.run runs/p1-xenc.run runs/p1-all.run \
#         runs/setup2.run --out evaluation/p1
#     python scripts/p1/p1_report.py
```

`scripts/evaluation/evaluate.py` now writes one comparison block per run against the baseline in `comparison.csv`, not only
the first two runs. `scripts/p1/p1_report.py` writes `evaluation/p1_summary.csv` and `evaluation/p1_summary.md` with
IN4 AP, MAP over the evaluated needs, deltas against `p1-baseline`, the independent top-50 audit counts for IN4,
rule counts, median latency and the `> 0.01` MAP-gain flag from the proposal's decision rule.

Treat the existing IN4 results as exploratory because the proposal was motivated by examining IN4. Do not tune on
IN4; use newly defined and judged development queries for parameter selection and report the final comparison on
held-out needs.
