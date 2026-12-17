"""How much of the exact nearest-neighbour list the HNSW search of the dense setup finds, for each efSearchScaleFactor.

The knn query parser searches the HNSW graph, which is approximate. The exact list comes from Solr too: every
listing that passes the filters sorted by the vectorSimilarity function (the same cosine, computed for all of them).
The overlap of the two top-k lists is the recall of the graph search. This does not depend on relevance, and it is
checked on the development queries (scripts/queries/dev/), never on the INs or the test queries.

Usage: python scripts/knn_recall.py [--queries "scripts/queries/dev/*.dense.json"] [--factors 1 2 4] [--k 100 1000]
"""
import argparse
import copy
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.solr.solr_query import run  # noqa: E402


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--queries", default="scripts/queries/dev/*.dense.json")
    ap.add_argument("--setup", default="configs/dense.json")
    ap.add_argument("--factors", nargs="+", type=float, default=[1, 2, 4])
    ap.add_argument("--k", nargs="+", type=int, default=[100, 1000])
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    args = ap.parse_args()
    solr = args.solr.rstrip("/")
    base = json.loads((ROOT / args.setup).read_text(encoding="utf-8"))
    top = max(args.k)

    for path in sorted(ROOT.glob(args.queries)):
        query = {**json.loads(path.read_text(encoding="utf-8")), "fields": "id,score", "limit": top}
        for spec in base["embeddings"]:
            field, param = spec["field"], spec["param"]
            exact_config = copy.deepcopy(base)
            exact_config["query"]["params"]["q"] = f"{{!func}}vectorSimilarity(FLOAT32,COSINE,{field},${param})"
            exact = [d["id"] for d in run(solr, exact_config, query)["docs"]]
            for factor in args.factors:
                config = copy.deepcopy(base)
                config["query"]["params"]["q"] = (f"{{!knn f={field} topK={top} efSearchScaleFactor={factor:g} "
                                                  f"v=${param}}}")
                start = time.perf_counter()
                found = [d["id"] for d in run(solr, config, query)["docs"]]
                seconds = time.perf_counter() - start
                overlap = "  ".join(f"top {k}: {len(set(found[:k]) & set(exact[:k])) / min(k, len(exact)):.3f}"
                                    for k in args.k)
                print(f"{path.name.split('.')[0]}  {field:14} factor {factor:g}: {overlap}  ({seconds:.2f} s)")


if __name__ == "__main__":
    main()
