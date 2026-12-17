"""P3 analyses that go with the report: the agreement with the manual filters of IN1 and IN2, and the sensitivity of
the results to a 1 km radius.

1. Agreement with the manual filters (evaluation/p3/concordance.csv). For IN1 (historic POI, Porto) and IN2 (beach,
   Lisboa) it compares
   - the listings that the manual POI filter of the query file keeps with the ones whose distance to a POI of the
     concept is at most 500 m (geo_features.agreement; the city area only, no municipality);
   - the final system with the manual filter (p3_v0) with the one that works the condition out of the text (p3_v1,
     runs made with --drop-poi-filters): AP, P@10, P@20 against the current qrels and how many of the top 10 and top
     20 listings they share.
2. Sensitivity to the radius (evaluation/p3/sensitivity_1km.csv and sensitivity_1km_candidates.csv). The criteria
   ask the rater to judge 0 and write "NM" when a listing fails only the distance, between 500 m and 1 km. Here those
   listings count as relevant, so the runs of the six variants are scored again as if "near" were 1 km. It changes the
   qrels only: the runs still filter at 500 m, and a 1 km run would bring listings that nobody judged. The second
   file counts the listings that are near at 500 m and at 1 km for each query.

Usage: python scripts/p3/analysis.py [--runs-p3 runs/p3] [--runs-in runs/p3_in]
Needs the runs of make runs SET=p3 and of run_p3.py on IN1-IN4 (the Usage of run_p3.py), geo_features.csv and
pytrec_eval.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np
import pytrec_eval

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import geo_features as gf  # noqa: E402

VARIANTS = ["v0", "vm", "v1", "v1_nofallback", "v2", "v3"]
MEASURES = {"map", "P_10", "P_20"}


def read_qrels(path):
    qrels = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        qid, _, docid, rel = line.split()
        qrels.setdefault(qid, {})[docid] = int(rel)
    return qrels


def read_run(path):
    run, rank = {}, {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        qid, _, docid, r, score, _ = line.split()
        run.setdefault(qid, {})[docid] = float(score)
        rank.setdefault(qid, []).append((int(r), docid))
    return run, {q: [d for _, d in sorted(v)] for q, v in rank.items()}


def score(qrels, run):
    """AP, P@10 and P@20 per query (trec_eval; an unjudged listing counts as not relevant)."""
    ev = pytrec_eval.RelevanceEvaluator({q: qrels.get(q, {}) for q in run}, MEASURES)
    return {q: {"ap": m["map"], "p10": m["P_10"], "p20": m["P_20"]} for q, m in ev.evaluate(run).items()}


def concordance(runs_in, qrels):
    sets = {r["need"]: r for r in gf.agreement(gf.load(), gf.RADIUS_M)}
    conditions = json.loads((runs_in / "conditions.json").read_text(encoding="utf-8"))
    v0, order0 = read_run(runs_in / "p3_v0.run")
    v1, order1 = read_run(runs_in / "p3_v1.run")
    s0, s1 = score(qrels, v0), score(qrels, v1)
    rows = []
    for need in ("IN1", "IN2"):
        row = dict(sets[need])
        row["municipalities"] = " + ".join(conditions[need]["municipalities"])
        row["automatic_in_those_municipalities"] = conditions[need]["listings_near"]
        for k in ("ap", "p10", "p20"):
            row[f"{k}_manual"] = round(s0[need][k], 4)
            row[f"{k}_automatic"] = round(s1[need][k], 4)
        for k in (10, 20):
            row[f"shared_top{k}"] = len(set(order0[need][:k]) & set(order1[need][:k]))
        rows.append(row)
    return rows


def near_miss(judgements):
    """The (qid, docid) of the listings that the rater wrote "NM" on."""
    rows = csv.DictReader(open(judgements, encoding="utf-8", newline=""))
    return {(r["qid"], r["docid"]) for r in rows if r["note"].startswith("NM")}


def sensitivity(runs_p3, qrels, nm):
    wide = {q: dict(d) for q, d in qrels.items()}
    for qid, docid in nm:
        wide[qid][docid] = 1
    out = []
    for v in VARIANTS:
        run, _ = read_run(runs_p3 / f"p3_{v}.run")
        a, b = score(qrels, run), score(wide, run)
        for q in sorted(run):
            out.append({"variant": f"p3_{v}", "qid": q, "relevant_500": sum(qrels[q].values()),
                        "relevant_1km": sum(wide[q].values()), "ap_500": round(a[q]["ap"], 4),
                        "ap_1km": round(b[q]["ap"], 4), "p10_500": round(a[q]["p10"], 4),
                        "p10_1km": round(b[q]["p10"], 4), "p20_500": round(a[q]["p20"], 4),
                        "p20_1km": round(b[q]["p20"], 4)})
    return out


def candidates(runs_p3):
    """Listings of the municipalities of each query that have every concept asked for within 500 m and within 1 km."""
    geo = gf.load()
    conditions = json.loads((runs_p3 / "conditions.json").read_text(encoding="utf-8"))
    rows = []
    for q, c in sorted(conditions.items()):
        if not c["near"]:
            continue
        keep = (geo["city"] == c["city"]) & geo["municipality"].isin(c["municipalities"])
        row = {"qid": q, "municipalities": " + ".join(c["municipalities"])}
        for radius, label in ((gf.RADIUS_M, "500"), (1000, "1km")):
            ok = keep.copy()
            for concept in c["near"]:
                ok &= geo[f"dist_{concept}"] <= radius
            row[f"candidates_{label}"] = int(ok.sum())
        rows.append(row)
    return rows


def write(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {path.relative_to(ROOT)} ({len(rows)} rows)")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-p3", default="runs/p3")
    ap.add_argument("--runs-in", default="runs/p3_in")
    ap.add_argument("--qrels-in", default="evaluation/qrels.txt")
    ap.add_argument("--qrels-p3", default="evaluation/p3/qrels.txt")
    ap.add_argument("--judgements", default="evaluation/p3/judgements_T.csv")
    ap.add_argument("--out", default="evaluation/p3")
    args = ap.parse_args()
    out = ROOT / args.out
    write(out / "concordance.csv", concordance(ROOT / args.runs_in, read_qrels(ROOT / args.qrels_in)))
    qrels = read_qrels(ROOT / args.qrels_p3)
    nm = near_miss(ROOT / args.judgements)
    print(f"{len(nm)} listings with NM; the others at 500 m to 1 km that were judged 0 without it are not counted")
    write(out / "sensitivity_1km.csv", sensitivity(ROOT / args.runs_p3, qrels, nm))
    write(out / "sensitivity_1km_candidates.csv", candidates(ROOT / args.runs_p3))


if __name__ == "__main__":
    main()
