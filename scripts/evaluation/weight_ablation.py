"""Ablation study of the weights of the reviews and of the POIs in setup 2 (^0.5 and ^0.3 in configs/setup2.json).

Runs the four information needs with every combination of --reviews and --pois weights. Each combination is applied the
same way to every need, so it is tested as one configuration, never tuned per need. With weight 0 the part is removed
from the query, so it neither scores nor retrieves listings.

Metrics come from trec_eval (trec_metrics in evaluate.py) on the same qrels for every combination:
  ap, p10, p50   listings without a judgement count as not relevant, as in evaluate.py
  ap_judged      AP of the run without its unjudged listings. If it ranks the combinations differently from ap, the
                 difference between them may come from missing judgements
  judged50       share of the top 50 with a judgement

Usage: python scripts/evaluation/weight_ablation.py [--reviews 0 0.25 0.5 1 1.5 2 3] [--pois 0 0.15 0.3 0.6] [--qrels evaluation/qrels.txt]
Writes evaluation/weight_ablation.csv (one row per combination and need, plus "all" = mean over the needs) and
runs/weights/*.run. Prints the MAP of each combination and the top-50 listings that have no judgement.
"""
import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.evaluation import evaluate  # noqa: E402
from scripts.evaluation.tie_ablation import QUERY_IDS  # noqa: E402
from scripts.solr.solr_query import run  # noqa: E402

# The end of each scored part of the setup's q, up to its weight
PARTS = {"reviews": 'v=$review_q}"^', "pois": 'v=$poi_q}"^'}


def reference_weights(q):
    return {name: float(q.split(end)[1].split()[0]) for name, end in PARTS.items()}


def with_weights(q, weights):
    """The setup's q with other weights; a part with weight 0 is removed."""
    parts = q.split(" _query_:")
    out = [parts[0]]
    for part in parts[1:]:
        name = next(n for n, end in PARTS.items() if end in part)
        if weights[name] > 0:
            out.append(part.split(PARTS[name])[0] + PARTS[name] + f"{weights[name]:g}")
    return " _query_:".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reviews", nargs="+", type=float, default=[0, 0.25, 0.5, 1, 1.5, 2, 3])
    ap.add_argument("--pois", nargs="+", type=float, default=[0, 0.15, 0.3, 0.6])
    ap.add_argument("--setup", default="configs/setup2.json")
    ap.add_argument("--qrels", default="evaluation/qrels.txt")
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    ap.add_argument("--out", default="evaluation/weight_ablation.csv")
    args = ap.parse_args()

    config = json.loads((ROOT / args.setup).read_text(encoding="utf-8"))
    base_q = config["query"]["params"]["q"]
    ref = reference_weights(base_q)
    assert with_weights(base_q, ref) == base_q, "the q of the setup does not have the expected form"
    evaluate.read_qrels(ROOT / args.qrels)
    qrels = evaluate.QRELS
    queries = {qid: json.loads((ROOT / "scripts/queries" / f"{qid.lower()}.{config['setup']}.json")
                               .read_text(encoding="utf-8")) for qid in QUERY_IDS}
    rundir = ROOT / "runs" / "weights"
    rundir.mkdir(parents=True, exist_ok=True)

    rows, unjudged = [], {qid: set() for qid in QUERY_IDS}
    for wr in sorted(set(args.reviews) | {ref["reviews"]}):
        for wp in sorted(set(args.pois) | {ref["pois"]}):
            config["query"]["params"]["q"] = with_weights(base_q, {"reviews": wr, "pois": wp})
            name, lines, mine = f"{config['setup']}.r{wr:g}.p{wp:g}", [], []
            for qid in QUERY_IDS:
                docs = run(args.solr.rstrip("/"), config, {**queries[qid], "fields": "id,score"})["docs"]
                ids = [d["id"] for d in docs]
                lines += [f"{qid} Q0 {d['id']} {i} {d['score']:.6f} {name}" for i, d in enumerate(docs, 1)]
                scores = {d["id"]: round(d["score"], 6) for d in docs}
                m, _ = evaluate.trec_metrics(scores, qrels[qid], [10, 50], qid)
                cond, _ = evaluate.trec_metrics({d: s for d, s in scores.items() if d in qrels[qid]}, qrels[qid], [10, 50], qid)
                missing = [d for d in ids[:50] if d not in qrels[qid]]
                unjudged[qid].update(missing)
                mine.append({"reviews": wr, "pois": wp, "qid": qid, "ap": m["ap"], "p10": m["p@10"], "p50": m["p@50"],
                             "ap_judged": cond["ap"], "judged50": 1 - len(missing) / 50})
            mine.append({"reviews": wr, "pois": wp, "qid": "all",
                         **{k: statistics.mean(r[k] for r in mine) for k in list(mine[0])[3:]}})
            rows += mine
            (rundir / f"{name}.run").write_text("\n".join(lines) + "\n", encoding="utf-8")

    with open(ROOT / args.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows({k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()} for r in rows)

    print("reviews  pois    MAP  MAP judged   P@10   P@50  judged@50   " + "    ".join(QUERY_IDS))
    for r in rows:
        if r["qid"] == "all":
            aps = [x["ap"] for x in rows if (x["reviews"], x["pois"]) == (r["reviews"], r["pois"])][:4]
            mark = " <- setup" if (r["reviews"], r["pois"]) == (ref["reviews"], ref["pois"]) else ""
            print(f"{r['reviews']:7.2f}  {r['pois']:4.2f}  {r['ap']:.3f}  {r['ap_judged']:10.3f}  {r['p10']:.3f}  "
                  f"{r['p50']:.3f}  {r['judged50']:9.3f}   " + "  ".join(f"{a:.3f}" for a in aps) + mark)
    print("\ntop-50 listings without a judgement:", {q: len(s) for q, s in unjudged.items()})
    print(f"wrote {args.out} and runs/weights/")


if __name__ == "__main__":
    main()
