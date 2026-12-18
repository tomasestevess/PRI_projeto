# Scripts layout

Run all commands from the repository root. `make` targets in the root `Makefile` already use these paths.

```
scripts/
├── data/          data collection and translation
├── solr/          Solr schema, indexing, querying and validation
├── evaluation/    pooling, judgement, metrics and ablations
├── p1/            P1 elevator-negation rules, reranking, audit and report
├── p3/            P3 location from the query: geo features, parser, runs, pool and tests
├── queries/       query JSON files and reusable block-join templates
├── requirements.txt
└── requirements-p1.txt
```

## Main commands

| Task | Command |
|---|---|
| Collect/process/translate | `make collect`, `make process`, `make translate` |
| Define schema and index | `make schema`, `make index` |
| Validate topics/queries/runs | `make check-queries`, `make check-runs` |
| Run setup 1 and 2 queries | `make run-queries` |
| P1 unit tests | `make p1-test` or `python scripts/p1/test_p1.py` |
| P1 variants | `make p1`, `make p1-xenc` |
| P3 unit tests | `make p3-test` or `python scripts/p3/test_p3.py` |
| P3 distances (once) | `python scripts/p3/geo_features.py` |
| Final system with P3 | `python scripts/p3/run_p3.py --queries scripts/queries/test --final-run runs/test/final_p3.run` (part of `make runs`) |
| P3 agreement with the manual filters and 1 km sensitivity | `make p3-analysis` |
| P3 runs, pool, judging and metrics | `make runs SET=p3`, `make pool SET=p3`, `make judge SET=p3 RATER=<letter>`, `make qrels SET=p3`, `make evaluate SET=p3` |
| P1 evaluation (its listings are in the M3 pool, `make pool`) | `make p1-evaluate` |
| Tie ablation | `make tie-ablation` |
| Build pool and judge | `make pool`, `make judge RATER=A`, `make qrels` |
| Agreement and main evaluation | `make agreement`, `make evaluate` |

## Notes

- Scripts in subpackages use package imports (`from scripts.solr.solr_query import ...`) and put the repository root
  on `sys.path`, so both `python scripts/<group>/<script>.py` and `python -m scripts.<group>.<script>` work from the
  repository root.
- `scripts/p1/` is the P1 experiment; see [docs/p1-negation.md](../docs/p1-negation.md) for details.
- `scripts/p3/` is the P3 experiment; the queries, the fixed parameters and the relevance criteria are in
  [docs/p3-relevance-criteria.md](../docs/p3-relevance-criteria.md). The scripts there import each other by name
  (`import geo_features`), so run them as `python scripts/p3/<script>.py`.
- `queries/` and the requirement files stay at the top of `scripts/`.
