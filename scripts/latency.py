"""Latency of the systems of the report, repeated: median and spread per system and need.

m3_runs.py times each query once, in the order of the files, so the first request of a core pays for the cold
caches (setup 2: 0.9 s on IN1 against about 0.1 s on the other needs). Here every system answers every need once
to warm up (not counted), then `--repeat` more times. The order is shuffled in each round, so no system always
runs right after the same other one.

What is timed, from the request to the parsed answer, as for the runs:
  setup1, setup2, dense, setup2_aspects   one Solr request for the top 1000 (fl=id,score); dense includes the
                                          encoding of the query by e5 (the model is loaded before timing)
  hybrid, p4_aspects                      the two requests (setup 2 or setup2_aspects, then dense), one after the
                                          other, and the RRF of their top 100 (scripts/hybrid.py)
  encode                                  the encoding of the query alone (e5, CPU), part of dense
  p1_rules, p1_xenc_tinybert              P1 on setup 2 (scripts/p1/p1_experiment.py): the request for the top
                                          1000 with the elevator fields, then the rules re-ranking, or the
                                          request for the reviews of the top 100 and the TinyBERT cross-encoder
  final, hybrid_xenc_tinybert             the same, on setup2_aspects for final, fused with dense by RRF
  final_rerank                            setup2_aspects and dense (top 1000 each) fused by RRF with depth 1000,
                                          then the request for the fields of the fused listings and the reviews
                                          of the top 100, the TinyBERT cross-encoder and, on elevator queries,
                                          the rules (scripts/final_system.py)
The P1 systems are only timed when named in --systems (the cross-encoder is loaded before timing).
Every request asks for 1000 listings, more than queryResultMaxDocsCached (200 in solrconfig.xml), so Solr's query
result cache never answers a repeated query; the filter and document caches are warm, as on a running server.

Writes evaluation/latency_m3.csv: one row per system and need (median, min, max in seconds over the repetitions),
plus "all" = the median over every repetition of every need.

Usage: python scripts/latency.py [--repeat 10] [--queries "scripts/queries/in*.{setup}.json"] [--systems ...]
       python scripts/latency.py --systems setup2 hybrid p1_rules final p1_xenc_tinybert hybrid_xenc_tinybert \
           --out evaluation/latency_p1.csv
"""
import argparse
import copy
import csv
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.final_system import rerank  # noqa: E402
from scripts.get_embeddings import query_vector  # noqa: E402
from scripts.hybrid import rrf  # noqa: E402
from scripts.m3_runs import aspects_variant, load, read_queries  # noqa: E402
from scripts.p1.p1_experiment import FIELDS as P1_FIELDS  # noqa: E402
from scripts.p1.p1_experiment import attach_children, load_cross_encoder, rank_documents, score_cross_encoder  # noqa: E402
from scripts.solr.solr_query import run, vector_params  # noqa: E402
K, DEPTH = 60, 100  # as scripts/hybrid.py
LIMIT = 1000
BASE = ["setup1", "setup2", "dense", "setup2_aspects", "hybrid", "p4_aspects", "encode"]
TINYBERT = "cross-encoder/ms-marco-TinyBERT-L2-v2"
XENC_DEPTH, CHILDREN = 100, 10  # as the defaults of p1_experiment.py


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=10)
    ap.add_argument("--queries", default="scripts/queries/in*.{setup}.json")
    ap.add_argument("--out", default="evaluation/latency_m3.csv")
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--systems", nargs="+", default=BASE)
    args = ap.parse_args()
    solr = args.solr.rstrip("/")
    configs = {s: load(s) for s in ("setup1", "setup2", "dense")}
    queries = {s: read_queries(args.queries, s) for s in configs}
    spec = configs["dense"]["embeddings"][0]
    query_vector("warm up", spec)  # loads the model
    with_aspects = aspects_variant("")

    def search(setup, qid, change=None):
        config, query = copy.deepcopy(configs[setup]), queries[setup][qid]
        if change:
            config, _ = change(config, query)
        return [d["id"] for d in run(solr, config, {**query, "fields": "id,score", "limit": LIMIT})["docs"]]

    model = load_cross_encoder(TINYBERT) if any("xenc" in s or s == "final_rerank" for s in args.systems) else None

    def p1(qid, variant, change=None):
        config, query = copy.deepcopy(configs["setup2"]), queries["setup2"][qid]
        if change:
            config, _ = change(config, query)
        query = {**query, "fields": P1_FIELDS, "limit": LIMIT}
        docs = run(solr, config, query)["docs"]
        scores = None
        if variant == "xenc":
            attach_children(solr, config, query, docs[:XENC_DEPTH], CHILDREN)
            scores = score_cross_encoder(model, query["query"], docs, XENC_DEPTH)
        ranked = rank_documents(docs, variant, query["query"], amenity_weight=0.15, rules_weight=0.20,
                                description_weight=0.60, xenc_weight=0.20, xenc_depth=XENC_DEPTH,
                                cross_scores=scores)
        return [d["id"] for d in ranked]

    def final_rerank(qid):
        fused = [d for d, _ in rrf([search("setup2", qid, with_aspects), search("dense", qid)], K, LIMIT)][:LIMIT]
        return rerank(solr, configs["setup2"]["core"], configs["setup2"], queries["setup2"][qid], fused, model,
                      xenc_depth=XENC_DEPTH, children=CHILDREN)

    systems = {
        "setup1": lambda q: search("setup1", q),
        "setup2": lambda q: search("setup2", q),
        "dense": lambda q: search("dense", q),
        "setup2_aspects": lambda q: search("setup2", q, with_aspects),
        "hybrid": lambda q: rrf([search("setup2", q), search("dense", q)], K, DEPTH),
        "p4_aspects": lambda q: rrf([search("setup2", q, with_aspects), search("dense", q)], K, DEPTH),
        "encode": lambda q: vector_params(configs["dense"], {"q": f"${spec['param']}"}, queries["dense"][q]["query"]),
        "p1_rules": lambda q: p1(q, "rules"),
        "final": lambda q: rrf([p1(q, "rules", with_aspects), search("dense", q)], K, DEPTH),
        "p1_xenc_tinybert": lambda q: p1(q, "xenc"),
        "hybrid_xenc_tinybert": lambda q: rrf([p1(q, "xenc"), search("dense", q)], K, DEPTH),
        "final_rerank": final_rerank,
    }
    unknown = set(args.systems) - set(systems)
    if unknown:
        ap.error(f"unknown systems: {', '.join(sorted(unknown))}")
    systems = {s: systems[s] for s in args.systems}
    qids = sorted(queries["setup2"])
    times = {(s, q): [] for s in systems for q in qids}
    rng = random.Random(args.seed)
    for rnd in range(args.repeat + 1):  # round 0 warms up the caches and is not counted
        order = [(s, q) for s in systems for q in qids]
        rng.shuffle(order)
        for s, q in order:
            start = time.perf_counter()
            systems[s](q)
            if rnd:
                times[(s, q)].append(time.perf_counter() - start)
        print(f"round {rnd}/{args.repeat}{' (warm-up)' if not rnd else ''}", flush=True)

    rows = []
    for s in systems:
        every = []
        for q in qids:
            t = times[(s, q)]
            every += t
            rows.append({"system": s, "qid": q, "median": statistics.median(t), "min": min(t), "max": max(t)})
        rows.append({"system": s, "qid": "all", "median": statistics.median(every), "min": min(every),
                     "max": max(every)})
    out = ROOT / args.out
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["system", "qid", "median", "min", "max", "repeat"])
        w.writeheader()
        for r in rows:
            w.writerow({**{k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()},
                        "repeat": args.repeat})
    print(f"\n{'system':16} " + " ".join(f"{q:>6}" for q in qids) + "    all (min-max)")
    for s in systems:
        by = {r["qid"]: r for r in rows if r["system"] == s}
        print(f"{s:16} " + " ".join(f"{by[q]['median']:6.3f}" for q in qids) +
              f"  {by['all']['median']:6.3f} ({by['all']['min']:.3f}-{by['all']['max']:.3f})")
    print(f"wrote {args.out} (median seconds over {args.repeat} repetitions)")


if __name__ == "__main__":
    main()
