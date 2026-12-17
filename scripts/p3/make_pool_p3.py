"""Builds the pool of the P3 queries (L01 to L05), to be judged by hand with scripts/evaluation/judge.py.

The pool is the one of scripts/evaluation/make_pool.py: the top k of every run of run_p3.py (v0, vm, v1, v1_nofallback,
v2, v3), merged without duplicates, with the display fields and the reviews and POIs that best match the query. The
CSV does not say which variant returned a listing or at which rank (that is in pool_sources.csv), so the raters are
not biased.

It has one more column, place_evidence, because the relevance of these queries depends on a place and a distance
(docs/p3-relevance-criteria.md): the municipality of the listing and, for every concept that the query asks to be
near, the nearest POI of that concept in the city area with its distance in metres, the one that geo_features.py
measures (straight line from the coordinates). It is shown for every listing, also when the POI is farther than
500 m, and it does not say whether the listing passes: the raters apply the criteria. The listings that a variant
leaves out are in the pool too, which is why the nearest POI is shown for all of them.

Usage: python scripts/p3/make_pool_p3.py [--k 20] [--runs "runs/p3/p3_*.run"] [--out evaluation/p3/pool.csv]
Needs Solr (setup 2), runs/p3/conditions.json and the runs written by run_p3.py, and geo_features.csv.
"""
import argparse
import csv
import glob
import json
import sys
from pathlib import Path

import pandas as pd
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # geo_features sits next to this file

import geo_features as gf  # noqa: E402
from scripts.evaluation.make_pool import build_pool, fetch_metadata, read_run, write_pool, write_sources  # noqa: E402
from scripts.solr.solr_query import content_words, with_synonyms  # noqa: E402


def place_evidence(qid, docids, near, geo_by_id, pois):
    """docid -> the text of the place_evidence cell of the listings of one query."""
    rows = geo_by_id.loc[docids]
    lines = {d: [f"Municipality: {m}"] for d, m in zip(docids, rows["municipality"])}
    for concept in near:
        types = gf.CONCEPTS[concept]
        for city, group in rows.groupby("city"):
            p = pois[(pois["city"] == city) & pois["type"].isin(types)].reset_index(drop=True)
            if p.empty:
                for d in group.index:
                    lines[d].append(f"{concept}: no POI of this type in the city area")
                continue
            dist, nearest = cKDTree(gf.dp.to_xyz(p["latitude"].to_numpy(), p["longitude"].to_numpy())).query(
                gf.dp.to_xyz(group["latitude"].to_numpy(), group["longitude"].to_numpy()))
            for d, m, i in zip(group.index, dist, nearest):
                if abs(m - group.loc[d, f"dist_{concept}"]) > 0.2:  # the table and this lookup measure the same thing
                    print(f"warning: {qid} {d} {concept}: {m:.1f} m here, {group.loc[d, f'dist_{concept}']} in geo_features")
                lines[d].append(f"{concept}: {p.loc[i, 'name'] or '(no name)'} ({p.loc[i, 'type']}), {m:.0f} m")
    return {d: "\n".join(v) for d, v in lines.items()}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--k", type=int, default=20, help="pool depth: top k of each run (default 20)")
    ap.add_argument("--children", type=int, default=3, help="reviews and POIs shown per listing")
    ap.add_argument("--runs", default="runs/p3/p3_*.run", help="glob pattern of the runs of run_p3.py")
    ap.add_argument("--conditions", default="runs/p3/conditions.json")
    ap.add_argument("--setup", default="configs/setup2.json")
    ap.add_argument("--queries", default="scripts/queries/p3")
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    ap.add_argument("--out", default="evaluation/p3/pool.csv")
    args = ap.parse_args()

    paths = sorted(glob.glob(str(ROOT / args.runs)))
    if not paths:
        sys.exit(f"no runs match {args.runs}: run scripts/p3/run_p3.py first")
    runs = {Path(p).stem: read_run(p) for p in paths}
    conditions = json.loads((ROOT / args.conditions).read_text(encoding="utf-8"))
    pool = build_pool(runs, args.k)
    source = json.loads((ROOT / args.setup).read_text(encoding="utf-8"))
    geo = gf.load()
    geo_by_id = geo.assign(solr_id="listing_" + geo["id"].astype(str)).set_index("solr_id")
    pois = pd.read_csv(gf.PROCESSED / "pois_clean.csv", usecols=["city", "name", "type", "latitude", "longitude"])

    meta, words, evidence = {}, {}, {}
    for qid in sorted(pool):
        query = json.loads((ROOT / args.queries / f"{qid.lower()}.setup2.json").read_text(encoding="utf-8"))
        words[qid] = with_synonyms(content_words(query["query"]).split(), source["synonyms"])
        docids = sorted(pool[qid])
        meta[qid] = fetch_metadata(args.solr.rstrip("/"), source, docids, query, args.children)
        evidence[qid] = place_evidence(qid, docids, conditions[qid]["near"], geo_by_id, pois)
        print(f"{qid}: {len(docids)} listings to judge ({len(runs)} runs, top {args.k}); near {conditions[qid]['near']}")

    out = ROOT / args.out
    write_pool(out, pool, meta, words, args.children)
    sources = out.with_name(f"{out.stem}_sources.csv")
    write_sources(sources, pool, {})
    with open(out, encoding="utf-8", newline="") as f:  # add the place_evidence column
        rows = list(csv.DictReader(f))
        header = list(rows[0])
    header.insert(header.index("condition_pois") + 1, "place_evidence")
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=header)
        w.writeheader()
        for r in rows:
            r["place_evidence"] = evidence[r["qid"]][r["docid"]]
            w.writerow(r)
    print(f"wrote {args.out} ({len(rows)} listings) and {sources.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
