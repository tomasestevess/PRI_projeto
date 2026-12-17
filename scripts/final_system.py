"""Run of the final system: setup 2 with the aspect signals, optionally re-ranked by a cross-encoder
(--xenc-model), re-ranked by the elevator rules of P1 on queries that ask for an elevator, then fused
with the dense run by RRF.

With --xenc-model, the top --xenc-depth (100) of the aspect run are reordered by the cross-encoder, as
the "xenc" variant of P1 does with setup 2 (its input is the description, the amenities and the reviews
of the listing that best match the query). The rules come after it, because the cross-encoder does not
read negation reliably and the rules correct exactly that.

The aspect run is the lexical part of P4 (runs/setup2_aspects.run). On a query that asks for
an elevator, its ranking is re-ranked as the "rules" variant of P1 does with setup 2: the
reciprocal rank plus 0.20 times the indexed polarity of the description and the reviews.
Other queries keep the aspect ranking. The result replaces setup 2 in RRF with the dense run
(scripts/hybrid.py, k=60, depth 100), as in the hybrid system.

    python scripts/final_system.py --base runs/setup2_aspects.run --queries scripts/queries \
        --out runs/final_lexical.run
    python scripts/hybrid.py --runs runs/final_lexical.run runs/dense.run --out runs/final.run --name final
    python scripts/final_system.py --xenc-model cross-encoder/ms-marco-TinyBERT-L2-v2 --out runs/final_xenc_lexical.run
"""
import argparse
import json
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.p1.p1_experiment import (  # noqa: E402
    ELEVATOR_QUERY_RE, FIELDS, attach_children, load_cross_encoder, rank_documents, score_cross_encoder)


def read_run(path):
    runs = defaultdict(list)
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        qid, _, docid, rank, *_ = line.split()
        runs[qid].append((int(rank), docid))
    return {qid: [docid for _, docid in sorted(rows)] for qid, rows in runs.items()}


def fetch(solr, core, ids):
    body = urllib.parse.urlencode({
        "q": "{!terms f=id}" + ",".join(ids), "fq": "doc_type:listing",
        "fl": FIELDS, "rows": len(ids), "wt": "json",
    }).encode()
    request = urllib.request.Request(f"{solr}/{core}/select", body,
                                     {"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(request) as response:
        docs = json.load(response)["response"]["docs"]
    return {doc["id"]: doc for doc in docs}


def rerank(solr, core, setup, query, ids, model=None, xenc_depth=100, children=10, rules_weight=0.20,
           description_weight=0.60, log=lambda message: None):
    """The ranking of one query after the re-rankers: the cross-encoder on the top xenc_depth (if a model is
    given), then the elevator rules (if the query asks for an elevator). Other queries keep the order of ids."""
    elevator = ELEVATOR_QUERY_RE.search(query["query"]) is not None
    if not (elevator or model):
        return list(ids)
    found = fetch(solr, core, ids)
    docs = [found.get(docid, {"id": docid}) for docid in ids]
    if model:
        attach_children(solr, setup, query, docs[:xenc_depth], children)
        scores = score_cross_encoder(model, query["query"], docs, xenc_depth)
        docs = rank_documents(docs, "xenc", query["query"], amenity_weight=0.0, rules_weight=0.0,
                              description_weight=description_weight, xenc_weight=0.0,
                              xenc_depth=xenc_depth, cross_scores=scores)
        log(f"top {xenc_depth} reordered by the cross-encoder")
    if elevator:
        docs = rank_documents(docs, "rules", query["query"], amenity_weight=0.0, rules_weight=rules_weight,
                              description_weight=description_weight, xenc_weight=0.0, xenc_depth=1)
        log(f"elevator query, {len(docs)} listings re-ranked by the rules")
    return [doc["id"] for doc in docs]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="runs/setup2_aspects.run")
    ap.add_argument("--queries", default="scripts/queries", help="folder with the <qid>.setup2.json files")
    ap.add_argument("--out", default="runs/final_lexical.run")
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    ap.add_argument("--core", default="airbnb_s2")
    ap.add_argument("--rules-weight", type=float, default=0.20)
    ap.add_argument("--description-weight", type=float, default=0.60)
    ap.add_argument("--xenc-model", help="cross-encoder that reorders the top --xenc-depth (default: none)")
    ap.add_argument("--xenc-depth", type=int, default=100)
    ap.add_argument("--children", type=int, default=10, help="reviews per listing read by the cross-encoder")
    ap.add_argument("--setup", default="configs/setup2.json")
    args = ap.parse_args()
    solr = args.solr.rstrip("/")
    setup = json.loads(Path(args.setup).read_text(encoding="utf-8"))
    model = load_cross_encoder(args.xenc_model) if args.xenc_model else None

    base = read_run(args.base)
    lines = []
    for qid in sorted(base):
        query = json.loads((Path(args.queries) / f"{qid.lower()}.setup2.json").read_text(encoding="utf-8"))
        ids = rerank(solr, args.core, setup, query, base[qid], model, xenc_depth=args.xenc_depth,
                     children=args.children, rules_weight=args.rules_weight,
                     description_weight=args.description_weight, log=lambda m: print(f"{qid}: {m}"))
        lines += [f"{qid} Q0 {docid} {rank} {len(ids) - rank + 1} final_lexical"
                  for rank, docid in enumerate(ids, 1)]
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
