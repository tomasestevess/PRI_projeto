"""Quality of the listing embeddings: the angle between the vector of the query and the vectors of the judged listings.

For each information need and each vector field of the dense setup (e5 and MiniLM), Solr gives the cosine between the query
and every judged listing with the vectorSimilarity function (exact, no HNSW), so nothing leaves Solr but the
numbers. Lucene's cosine score is (1 + cos) / 2, so cos = 2 * score - 1 and the angle is arccos(cos). A good embedding
puts the relevant listings at smaller angles than the non-relevant ones; the separation is measured by
  gap   mean angle of the non-relevant - mean angle of the relevant (degrees; larger is better)
  auc   probability that a random relevant listing has a smaller angle than a random non-relevant one (0.5 = chance)

Only judged listings are compared, and the pool came mostly from the lexical setups, so the non-relevant ones are
those that the lexical search found and the raters rejected: the hard cases, not random listings.

Usage: python scripts/embedding_quality.py [--qrels evaluation/qrels.txt] [--setup configs/dense.json]
Writes evaluation/embedding_angles.csv (one row per need, model and listing), evaluation/embedding_quality.csv (gap
and auc per need and model, plus "all") and evaluation/figures/embedding_angles.png/.pdf.
"""
import argparse
import csv
import json
import math
import statistics
import urllib.parse
import urllib.request
from pathlib import Path

from get_embeddings import query_vector

ROOT = Path(__file__).resolve().parent.parent
# Categorical slots 1 and 2 of the reference palette (blue, orange): a validated pair
SHORT = {"multilingual-e5-small": "e5", "all-MiniLM-L6-v2": "MiniLM"}
COLORS = {"relevant": "#257de0", "not relevant": "#f47230"}


def read_qrels(path):
    qrels = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            qid, _, docid, rel = line.split()[:4]
            qrels.setdefault(qid, {})[docid] = int(rel) > 0
    return qrels


def cosines(solr, core, field, vector, ids):
    """docid -> cosine of the query with each listing, computed by Solr."""
    params = {"q": "{!terms f=id v=$ids}", "ids": ",".join(ids), "rows": len(ids), "wt": "json",
              "fl": f"id,sim:vectorSimilarity(FLOAT32,COSINE,{field},$qv)", "qv": vector}
    body = urllib.parse.urlencode(params).encode()
    docs = json.loads(urllib.request.urlopen(urllib.request.Request(f"{solr}/{core}/select", body),
                                             timeout=120).read())["response"]["docs"]
    return {d["id"]: 2 * d["sim"] - 1 for d in docs}


def auc(relevant, other):
    """P(angle of a relevant < angle of a non-relevant), ties count half."""
    if not relevant or not other:
        return float("nan")
    wins = sum((r < o) + 0.5 * (r == o) for r in relevant for o in other)
    return wins / (len(relevant) * len(other))


def plot(rows, models, qids, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    fig, axes = plt.subplots(len(models), len(qids), figsize=(4.5, 1.6 * len(models) + 0.3), sharey=True,
                             squeeze=False)
    rng = np.random.default_rng(53)
    for i, model in enumerate(models):
        for j, qid in enumerate(qids):
            ax = axes[i][j]
            for x, label in enumerate(COLORS):
                values = [r["angle"] for r in rows if (r["model"], r["qid"], r["label"]) == (model, qid, label)]
                if not values:
                    continue
                ax.boxplot([values], positions=[x], widths=0.5, showfliers=False,
                           medianprops={"color": "#333333", "linewidth": 1.2}, boxprops={"color": "#999999", "linewidth": 0.6},
                           whiskerprops={"color": "#999999", "linewidth": 0.6}, capprops={"color": "#999999", "linewidth": 0.6})
                ax.scatter(x + rng.uniform(-0.18, 0.18, len(values)), values, s=3, color=COLORS[label],
                           alpha=0.6, linewidths=0, label=label if (i, j) == (0, 0) else None)
            ax.set_xticks([0, 1], ["rel.", "not rel."], fontsize=6)
            ax.tick_params(axis="both", labelsize=6, length=2, pad=1)
            ax.grid(axis="y", color="#e5e5e5", linewidth=0.5)
            ax.set_axisbelow(True)
            for side in ("top", "right"):
                ax.spines[side].set_visible(False)
            if i == 0:
                ax.set_title(qid, fontsize=7, pad=3)
            if j == 0:
                ax.set_ylabel(f"{SHORT.get(model, model)}\nangle (degrees)", fontsize=6)
    # The tick labels name the two groups, so no legend is needed
    fig.tight_layout(pad=0.3, w_pad=0.4, h_pad=0.6)
    for ext in ("png", "pdf"):
        fig.savefig(out.with_suffix(f".{ext}"), dpi=200)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qrels", default="evaluation/qrels.txt")
    ap.add_argument("--setup", default="configs/dense.json")
    ap.add_argument("--queries", default="scripts/queries")
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    args = ap.parse_args()
    config = json.loads((ROOT / args.setup).read_text(encoding="utf-8"))
    qrels = read_qrels(ROOT / args.qrels)
    qids = sorted(qrels)

    rows, summary = [], []
    for spec in config["embeddings"]:
        model = spec["model"].split("/")[-1]
        for qid in qids:
            query = json.loads((ROOT / args.queries / f"{qid.lower()}.{config['setup']}.json").read_text(encoding="utf-8"))
            cos = cosines(args.solr.rstrip("/"), config["core"], spec["field"], query_vector(query["query"], spec),
                          list(qrels[qid]))
            for docid, c in cos.items():
                rows.append({"qid": qid, "model": model, "docid": docid,
                             "label": "relevant" if qrels[qid][docid] else "not relevant",
                             "cosine": round(c, 4), "angle": round(math.degrees(math.acos(max(-1, min(1, c)))), 2)})
            mine = [r for r in rows if (r["model"], r["qid"]) == (model, qid)]
            rel = [r["angle"] for r in mine if r["label"] == "relevant"]
            other = [r["angle"] for r in mine if r["label"] == "not relevant"]
            summary.append({"qid": qid, "model": model, "relevant": len(rel), "not_relevant": len(other),
                            "angle_relevant": statistics.mean(rel), "angle_not_relevant": statistics.mean(other),
                            "gap": statistics.mean(other) - statistics.mean(rel), "auc": auc(rel, other)})
        mine = [s for s in summary if s["model"] == model]
        summary.append({"qid": "all", "model": model, **{k: statistics.mean(s[k] for s in mine)
                                                          for k in list(mine[0])[2:]}})

    out = ROOT / "evaluation"
    for name, data in [("embedding_angles.csv", rows), ("embedding_quality.csv", summary)]:
        with open(out / name, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows({k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()} for r in data)
    models = [spec["model"].split("/")[-1] for spec in config["embeddings"]]
    plot(rows, models, qids, out / "figures" / "embedding_angles.png")
    print(f"{'need':5} {'model':22} {'rel':>4} {'non':>4} {'angle rel':>9} {'angle non':>9} {'gap':>6} {'auc':>5}")
    for s in summary:
        print(f"{s['qid']:5} {s['model']:22} {s['relevant']:4.0f} {s['not_relevant']:4.0f} {s['angle_relevant']:9.1f} "
              f"{s['angle_not_relevant']:9.1f} {s['gap']:6.1f} {s['auc']:5.2f}")
    print("wrote evaluation/embedding_angles.csv, evaluation/embedding_quality.csv, evaluation/figures/embedding_angles.png")


if __name__ == "__main__":
    main()
