"""P3 in every system of the M3: the place and the POIs that a query asks for, found in its text (query_parser.py) and
used as a hard filter or as a boost by distance (geo_features.py). run_p3.py does the same on the final system only,
with its own variants (v0 to v3); this script adds setup 2, dense and hybrid, for the ablation by system.

For each query the parser gives the municipality and the concepts that must be near ("near the beach"). The
municipalities searched are the one named plus, when it (almost) has no listing near a concept, its neighbours
(geo_features.expand, the fallback of the proposal). Variants, each one a change of the query files only:

  none     the text and the filters of the query file without any POI filter. For the INs this removes the manual
           POI filter ({!parent ... doc_type:poi ...}); the other filters (city, accommodates) stay. For the P3
           queries it is the query file as it is
  manual   the query file as it is, with the manual POI filter of the M2 (INs only; for the P3 queries it is none)
  muni     none + the municipalities (fq on neighbourhood_group_cleansed)
  filter   muni + every concept within RADIUS_M (500 m) of the listing: fq on the ids that pass
  boost    muni + the score of each listing multiplied by the product over the concepts of 1 / (1 + d / 200), d the
           metres to the nearest POI of the concept, on the top 1000 of the system (no listing is removed)

A query where the parser finds no place and no concept is the same in every variant. All parameters (500 m, 200 m,
the fallback) were fixed in geo_features.py and docs/p3-relevance-criteria.md before any run.

Systems, as in the M3 (the change is applied to every retrieval part before the fusion):
  setup2   lexical
  dense    knn on the e5 vectors (the fq are pre-filters of the knn search)
  hybrid   RRF (k=60, depth 100) of setup2 and dense, as runs/hybrid.run
  final    RRF (depth 1000) of setup2 with the aspect signals of P4 and dense, then the cross-encoder on the top 100
           and the P1 rules (scripts/final_system.py), as runs/final.run

Usage: python scripts/p3/run_p3_systems.py                         P3 queries -> runs/p3_systems/p3/
       python scripts/p3/run_p3_systems.py --queries scripts/queries --qids IN1 IN2 IN3 IN4 --out runs/p3_systems/in
       python scripts/p3/run_p3_systems.py --queries scripts/queries/test --out runs/p3_systems/test --variants none filter boost
Runs are written to <out>/<system>_<variant>.run; the time of each query (parser, Solr requests, fusion and
re-ranking) to <out>/latency.csv.
"""
import argparse
import copy
import csv
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # geo_features and query_parser sit next to this file
import geo_features as gf  # noqa: E402
from query_parser import QueryParser  # noqa: E402
from scripts.hybrid import rrf  # noqa: E402
from scripts.m3_runs import aspects_variant  # noqa: E402
from scripts.solr.solr_query import run  # noqa: E402

BOOST_SCALE_M = 200  # boost 1 / (1 + d / 200): 1 at the POI, 0.71 at 80 m, 0.5 at 200 m, 0.29 at 500 m
VARIANTS = ["none", "manual", "muni", "filter", "boost"]
SYSTEMS = ["setup2", "dense", "hybrid", "final"]
XENC = "cross-encoder/ms-marco-TinyBERT-L2-v2"
POI_FILTER = re.compile(r"doc_type:poi")


def load(name):
    return json.loads((ROOT / "configs" / f"{name}.json").read_text(encoding="utf-8"))


class Geo:
    """The conditions that P3 reads from the text of a query."""

    def __init__(self):
        self.df = gf.load()
        self.df["docid"] = "listing_" + self.df["id"].astype(str)
        self.parser = QueryParser(self.df)

    def conditions(self, text):
        p = self.parser.parse(text)
        munis = None
        if p.municipality:
            munis = [p.municipality]
            for concept in p.near:
                for m in gf.expand(self.df, p.city, p.municipality, concept)["municipality"]:
                    if m not in munis:
                        munis.append(m)
        rows = self.df if munis is None else self.df[self.df["municipality"].isin(munis)]
        if p.city:
            rows = rows[rows["city"] == p.city]
        near = rows
        for concept in p.near:
            near = near[near[f"dist_{concept}"] <= gf.RADIUS_M]
        boost = {}
        if p.near:
            factor = 1.0
            for concept in p.near:
                factor = factor / (1 + self.df[f"dist_{concept}"].fillna(1e9) / BOOST_SCALE_M)
            boost = dict(zip(self.df["docid"], factor))
        return {"parsed": p, "munis": munis, "near_ids": list(near["docid"]), "boost": boost}


def variant_query(query, variant, cond):
    """The query file of a variant: the filters change, the text never does."""
    q = copy.deepcopy(query)
    if variant != "manual":
        q["filter"] = [f for f in q["filter"] if not POI_FILTER.search(f)]
    p = cond["parsed"]
    if variant in ("muni", "filter", "boost") and cond["munis"]:
        q["filter"].append("neighbourhood_group_cleansed:(" + " OR ".join(f'"{m}"' for m in cond["munis"]) + ")")
    if variant == "filter" and p.near:
        q["filter"].append("{!terms f=id}" + ",".join(cond["near_ids"]) if cond["near_ids"] else "id:none")
    q["fields"] = "id,score"
    q["limit"] = 1000
    return q


def solr_docs(solr, config, query, variant, cond):
    docs = run(solr, config, query)["docs"]
    ranked = [(d["id"], float(d["score"])) for d in docs]
    if variant == "boost" and cond["boost"]:
        ranked = sorted(((i, s * cond["boost"].get(i, 0.0)) for i, s in ranked), key=lambda x: -x[1])
    return ranked


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queries", default="scripts/queries/p3", help="folder of <qid>.setup2.json and <qid>.dense.json")
    ap.add_argument("--qids", nargs="+", help="default: every query of the folder")
    ap.add_argument("--out", default="runs/p3_systems/p3")
    ap.add_argument("--variants", nargs="+", default=VARIANTS, choices=VARIANTS)
    ap.add_argument("--systems", nargs="+", default=SYSTEMS, choices=SYSTEMS)
    ap.add_argument("--xenc-model", default=XENC)
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    args = ap.parse_args()
    solr, out = args.solr.rstrip("/"), ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    folder = ROOT / args.queries
    qids = args.qids or sorted({p.name.split(".")[0].upper() for p in folder.glob("*.setup2.json")})
    configs = {"setup2": load("setup2"), "dense": load("dense")}
    aspects = aspects_variant("")
    geo = Geo()
    model = None
    if "final" in args.systems:
        from scripts.final_system import rerank
        from scripts.p1.p1_experiment import load_cross_encoder
        model = load_cross_encoder(args.xenc_model)
    run(solr, configs["dense"], {"query": "warm up", "filter": ["doc_type:listing"], "fields": "id", "limit": 1})

    lines = {f"{s}_{v}": [] for s in args.systems for v in args.variants}
    timings = []
    for qid in qids:
        files = {s: json.loads((folder / f"{qid.lower()}.{s}.json").read_text(encoding="utf-8"))
                 for s in ("setup2", "dense")}
        start = time.perf_counter()
        cond = geo.conditions(files["setup2"]["query"])
        parse_s = time.perf_counter() - start
        p = cond["parsed"]
        print(f"{qid}: {p.query!r} -> near {p.near}, municipalities {cond['munis']}, "
              f"{len(cond['near_ids'])} listings pass the filter")
        for variant in args.variants:
            t = {"setup2": parse_s, "dense": parse_s}
            ranked = {}
            for part in ("setup2", "dense", "setup2_aspects"):
                if part == "setup2_aspects" and "final" not in args.systems:
                    continue
                base = "dense" if part == "dense" else "setup2"
                config = copy.deepcopy(configs[base])
                if part == "setup2_aspects":
                    config, _ = aspects(config, files["setup2"])
                start = time.perf_counter()
                ranked[part] = solr_docs(solr, config, variant_query(files[base], variant, cond), variant, cond)
                t[part] = t.get(part, 0) + time.perf_counter() - start
            runs = {"setup2": ranked["setup2"], "dense": ranked["dense"]}
            if "hybrid" in args.systems:
                start = time.perf_counter()
                fused = rrf([[i for i, _ in ranked["setup2"]], [i for i, _ in ranked["dense"]]], 60, 100)
                runs["hybrid"] = fused[:1000]
                t["hybrid"] = t["setup2"] + t["dense"] + time.perf_counter() - start
            if "final" in args.systems:
                start = time.perf_counter()
                fused = rrf([[i for i, _ in ranked["setup2_aspects"]], [i for i, _ in ranked["dense"]]], 60, 1000)
                ids = [i for i, _ in fused[:1000]]
                ids = rerank(solr, configs["setup2"]["core"], configs["setup2"], files["setup2"], ids, model)
                runs["final"] = [(i, len(ids) - r) for r, i in enumerate(ids)]
                t["final"] = t["setup2_aspects"] + t["dense"] + time.perf_counter() - start
            for system in args.systems:
                name = f"{system}_{variant}"
                lines[name] += [f"{qid} Q0 {i} {r} {s:.6f} {name}" for r, (i, s) in enumerate(runs[system], 1)]
                timings.append({"system": name, "qid": qid, "seconds": round(t[system], 3)})
    for name, rows in lines.items():
        (out / f"{name}.run").write_text("\n".join(rows) + "\n", encoding="utf-8")
    with open(out / "latency.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["system", "qid", "seconds"])
        w.writeheader()
        w.writerows(timings)
    print(f"wrote {len(lines)} runs and latency.csv to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
