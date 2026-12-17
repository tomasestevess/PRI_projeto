"""P3 (p3_location): the final system with the conditions that the text of the query states about the place.

For each query the dictionary parser (query_parser.py) finds the concepts that the listing must be near ("beach" in
"close to the beach") and the municipality, and geo_features.py gives the listings that satisfy them. The final
system is the one of the Makefile (setup 2 with the aspect signals and the dense run fused by RRF, depth 1000, then
the cross-encoder on the top 100 and the elevator rules, scripts/final_system.py); P3 only changes which listings
the two searches may return, or how the final ranking is ordered. Variants (the names are the ones of the files):

  v0   the final system, no P3: the query files as they are
  vm   the municipality named in the query (and, if the query asks for a concept the municipality does not have, the
       neighbouring municipalities that do: geo_features.expand), nothing else. It separates the effect of the
       municipality from the effect of the distance
  v1   vm and a POI of every concept asked for within 500 m, as a hard filter on both searches. This is p3_location
       (fixed before any run); v2 and v3 are the comparison with a boost that the proposal asks for
  v1_nofallback
       v1 with the municipality of the query only (the same as v1 when the fallback adds nothing)
  v2   the ranking of vm multiplied, for each concept, by 1 / (1 + d / 200), d being the distance in metres to the
       nearest POI of the concept; the listing keeps its place in the final ranking through 1 / (60 + rank), as the
       reciprocal rank of RRF, because the cross-encoder gives no score to multiply
  v3   as v2, but with d the distance to the nearest zone (DBSCAN cluster of POIs) for the concepts of
       ZONE_CONCEPTS, the only ones that have useful zones (geo_features.py report); the other concepts keep the
       distance to the nearest POI, so v3 differs from v2 only on those queries

A query where the parser finds neither a concept nor a municipality gets the ranking of v0 in every variant, so every
run file has every query. The parameters are fixed here and in geo_features.py before any evaluation.

With --drop-poi-filters the POI filters of the query file ({!parent ...}, the manual filters of IN1 and IN2) are taken
out of every variant but v0, so that the automatic conditions replace them: v0 is then the system with the manual
filter, and v1 the one that works the filter out of the text.

Usage: python scripts/p3/run_p3.py --queries scripts/queries/p3 --out runs/p3
       python scripts/p3/run_p3.py --queries scripts/queries --qids IN1 IN2 --drop-poi-filters --out runs/p3_in
Needs Solr with setup 2 and dense indexed, data/processed/geo_features.csv (python scripts/p3/geo_features.py) and
sentence-transformers for the cross-encoder (--no-xenc leaves it out of every variant).
"""
import argparse
import copy
import json
import re
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # geo_features and query_parser sit next to this file

import geo_features as gf  # noqa: E402
from query_parser import QueryParser  # noqa: E402
from scripts.final_system import rerank as final_rerank  # noqa: E402
from scripts.hybrid import rrf  # noqa: E402
from scripts.m3_runs import aspects_variant, load as load_config  # noqa: E402
from scripts.p1.p1_experiment import load_cross_encoder  # noqa: E402
from scripts.solr.solr_query import run, vector_params  # noqa: E402

# The final system, as in the Makefile (hybrid.py --depth 1000 with k=60, then final_system.py)
RRF_K, RRF_DEPTH, LIMIT = 60, 1000, 1000
XENC = "cross-encoder/ms-marco-TinyBERT-L2-v2"
# P3, fixed before any run (the radius, the zones and the fallback are in geo_features.py)
BOOST_SCALE_M = 200          # boost = 1 / (1 + d / 200)
ZONE_CONCEPTS = {"historic"}  # concepts whose boost uses the distance to a zone (v3)
VARIANTS = ["v0", "vm", "v1", "v1_nofallback", "v2", "v3"]


def solr_id(listing_id):
    return f"listing_{listing_id}"  # the id of a listing document in the index


def city_of(query):
    """The city area of the filters of a query file ("city:lisboa")."""
    for f in query.get("filter", []):
        m = re.fullmatch(r"city:(\w+)", f)
        if m:
            return m.group(1)
    return None


def make_plan(parser, geo, query):
    """What P3 gets out of one query: the concepts, the municipalities and the listings that satisfy them (as ids of
    the index; None where a condition does not apply)."""
    parsed = parser.parse(query["query"])
    city = city_of(query) or parsed.city
    municipality = parsed.municipality
    if municipality and parsed.city != city:  # a place of the other city area than the filter: not usable
        print(f"  warning: {municipality!r} is not in the city area {city!r} of the filter, ignored")
        municipality = None
    near = list(parsed.near)
    in_city = geo["city"] == city if city else np.ones(len(geo), dtype=bool)
    plan = {"near": near, "mentioned": list(parsed.mentioned), "city": city, "municipality": municipality,
            "municipalities": None, "ids_m": None, "ids_near": None, "ids_near_requested": None}
    if municipality:
        chosen = [municipality]
        for concept in near:
            for name in gf.expand(geo, city, municipality, concept)["municipality"]:
                if name not in chosen:
                    chosen.append(name)
        plan["municipalities"] = chosen
        plan["ids_m"] = [solr_id(i) for i in geo.loc[in_city & geo["municipality"].isin(chosen), "id"]]
    if near:
        def near_all(selection):
            for concept in near:
                selection = selection & (geo[f"dist_{concept}"] <= gf.RADIUS_M)
            return [solr_id(i) for i in geo.loc[selection, "id"]]
        chosen = plan["municipalities"]
        plan["ids_near"] = near_all(in_city & (geo["municipality"].isin(chosen) if chosen else True))
        if municipality and len(chosen) > 1:  # the fallback added municipalities
            plan["ids_near_requested"] = near_all(in_city & (geo["municipality"] == municipality))
    return plan


def restricted(query, ids, drop_poi):
    """The query file with the listings limited to `ids` (a filter by id, so no reindex) and, with drop_poi, without
    its manual POI filters."""
    q = copy.deepcopy(query)
    q["filter"] = [f for f in q.get("filter", []) if not (drop_poi and f.startswith("{!parent"))]
    if ids is not None:
        q["filter"].append("{!terms f=id}" + (",".join(ids) if ids else "none"))
    return q


class System:
    """The final system for one query: both searches, RRF, cross-encoder and rules."""

    def __init__(self, solr, xenc):
        self.solr = solr
        self.setup2, self.dense = load_config("setup2"), load_config("dense")
        self.model = load_cross_encoder(xenc) if xenc else None
        self.aspects = aspects_variant("")  # P4: the aspect signal boost, as in the final system
        for config in (self.setup2, self.dense):  # load the query encoders before timing
            for spec in config.get("embeddings", []):
                vector_params({"embeddings": [spec]}, {"q": f"${spec['param']}"}, "warm up")

    def search(self, config, query, change=None):
        config = copy.deepcopy(config)
        if change:
            config, _ = change(config, query)
        return [d["id"] for d in run(self.solr, config, {**query, "fields": "id,score"})["docs"]]

    def final(self, query):
        """The ids of the final ranking of one query; the same file serves both searches (the texts are equal)."""
        lexical = self.search(self.setup2, query, self.aspects)
        dense = self.search(self.dense, query)
        fused = [d for d, _ in rrf([lexical, dense], RRF_K, RRF_DEPTH)[:LIMIT]]
        return final_rerank(self.solr, self.setup2["core"], self.setup2, query, fused, self.model)


def boosted(ids, geo_by_id, near, zones):
    """The ranking `ids` reordered by 1 / (60 + rank) times 1 / (1 + d / 200) for each concept in `near`; a listing
    without a distance gets no boost at all (0). zones: use the distance to the zone for ZONE_CONCEPTS."""
    boost = np.ones(len(ids))
    for concept in near:
        column = f"zone_{concept}_m" if zones and concept in ZONE_CONCEPTS else f"dist_{concept}"
        d = geo_by_id[column].reindex(ids).to_numpy(dtype=float)
        boost *= np.nan_to_num(1.0 / (1.0 + d / BOOST_SCALE_M), nan=0.0)
    score = boost / (RRF_K + np.arange(1, len(ids) + 1))
    order = sorted(range(len(ids)), key=lambda i: (-score[i], i))
    return [ids[i] for i in order]


def write_run(path, ranking, name):
    lines = [f"{qid} Q0 {docid} {rank} {len(ids) - rank + 1} {name}"
             for qid, ids in sorted(ranking.items()) for rank, docid in enumerate(ids, 1)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--queries", default="scripts/queries/p3", help="folder with <qid>.setup2.json (and .dense.json)")
    ap.add_argument("--qids", nargs="+", help="only these queries (default: every <qid>.setup2.json of the folder)")
    ap.add_argument("--out", default="runs/p3")
    ap.add_argument("--drop-poi-filters", action="store_true")
    ap.add_argument("--no-xenc", action="store_true", help="no cross-encoder (the hybrid ranking, plus the rules)")
    ap.add_argument("--xenc-model", default=XENC)
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    args = ap.parse_args()

    if not gf.OUT.exists():
        sys.exit(f"{gf.OUT} does not exist: run python scripts/p3/geo_features.py first")
    geo = gf.load()
    geo_by_id = geo.assign(solr_id=geo["id"].map(solr_id)).set_index("solr_id")
    parser = QueryParser(geo)
    folder = ROOT / args.queries
    files = sorted(folder.glob("*.setup2.json"))
    queries = {p.name.split(".")[0].upper(): json.loads(p.read_text(encoding="utf-8")) for p in files}
    if args.qids:
        queries = {q: queries[q.upper()] for q in args.qids}
    if not queries:
        sys.exit(f"no *.setup2.json in {folder}")
    dense = {q: json.loads((folder / f"{q.lower()}.dense.json").read_text(encoding="utf-8")) for q in queries}
    for q, query in queries.items():  # the same text, filters and limit in both searches (as in the other sets)
        if {k: v for k, v in query.items() if k != "description"} != {k: v for k, v in dense[q].items()
                                                                       if k != "description"}:
            sys.exit(f"{q}: the setup2 and the dense query files differ")

    system = System(args.solr.rstrip("/"), None if args.no_xenc else args.xenc_model)
    out = ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    ranking = {v: {} for v in VARIANTS}
    report = {}
    for qid, base in queries.items():
        plan = make_plan(parser, geo, base)
        seconds, r = {}, {}

        def solve(name, query):
            start = time.perf_counter()
            r[name] = system.final(query)
            seconds[name] = round(time.perf_counter() - start, 2)

        solve("v0", base)
        drop = args.drop_poi_filters
        if plan["ids_m"] is not None:
            solve("vm", restricted(base, plan["ids_m"], drop))
        else:
            r["vm"] = r["v0"]
        if plan["ids_near"] is not None:
            solve("v1", restricted(base, plan["ids_near"], drop))
        else:
            r["v1"] = r["vm"]
        if plan["ids_near_requested"] is not None:
            solve("v1_nofallback", restricted(base, plan["ids_near_requested"], drop))
        else:
            r["v1_nofallback"] = r["v1"]
        if plan["near"]:
            r["v2"] = boosted(r["vm"], geo_by_id, plan["near"], zones=False)
            r["v3"] = (boosted(r["vm"], geo_by_id, plan["near"], zones=True)
                       if ZONE_CONCEPTS & set(plan["near"]) else r["v2"])
        else:
            r["v2"] = r["v3"] = r["vm"]
        for v in VARIANTS:
            ranking[v][qid] = r[v]
        report[qid] = {"query": base["query"], **{k: plan[k] for k in ("near", "mentioned", "city", "municipality",
                                                                      "municipalities")},
                       "listings_municipalities": None if plan["ids_m"] is None else len(plan["ids_m"]),
                       "listings_near": None if plan["ids_near"] is None else len(plan["ids_near"]),
                       "listings_near_requested_only": (None if plan["ids_near_requested"] is None
                                                        else len(plan["ids_near_requested"])),
                       "seconds": seconds, "results": {v: len(r[v]) for v in VARIANTS}}
        print(f"{qid}: {base['query']!r}\n  near={plan['near']} mentioned={plan['mentioned']} city={plan['city']} "
              f"municipalities={plan['municipalities']}\n  listings: municipalities {report[qid]['listings_municipalities']}, "
              f"near {report[qid]['listings_near']}; results per variant {report[qid]['results']}; "
              f"seconds {seconds}", flush=True)

    for v in VARIANTS:
        write_run(out / f"p3_{v}.run", ranking[v], f"p3_{v}")
    (out / "conditions.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {args.out}/p3_<variant>.run for {', '.join(VARIANTS)} and conditions.json")


if __name__ == "__main__":
    main()
