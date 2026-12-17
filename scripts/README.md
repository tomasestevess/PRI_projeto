# Scripts layout

Run all commands from the repository root. `make` targets in the root `Makefile` already use these paths.

```
scripts/
├── data/          data collection and translation
├── solr/          Solr schema, indexing, querying and validation
├── evaluation/    pooling, judgement, metrics and ablations
├── p1/            P1 elevator-negation rules, reranking, audit and report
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
| P1 evaluation (its listings are in the M3 pool, `make pool`) | `make p1-evaluate` |
| Tie ablation | `make tie-ablation` |
| Build pool and judge | `make pool`, `make judge RATER=A`, `make qrels` |
| Agreement and main evaluation | `make agreement`, `make evaluate` |

## Notes

- Scripts in subpackages use package imports (`from scripts.solr.solr_query import ...`) and put the repository root
  on `sys.path`, so both `python scripts/<group>/<script>.py` and `python -m scripts.<group>.<script>` work from the
  repository root.
- `scripts/p1/` is the P1 experiment; see [docs/p1-negation.md](../docs/p1-negation.md) for details.
- `queries/` and the requirement files stay at the top of `scripts/`.
