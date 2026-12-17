"""Re-ranking of the final system, applied to a fused run (--base).

The final system fuses setup 2 with the aspect signals (runs/setup2_aspects.run, the lexical part of P4) and the
dense run by RRF (scripts/hybrid.py, k=60, depth 1000). This script then reorders the top --xenc-depth (100) of
the fused run with a cross-encoder (--xenc-model; the final system uses ms-marco-TinyBERT-L2-v2), whose input is
the amenities, the description and the reviews of each listing that best match the query, and finally, on a
query that asks for an elevator, re-ranks the whole run with the rules of P1: the reciprocal rank plus 0.20 times
the indexed polarity of the description and the reviews. The rules come after the cross-encoder, because the
cross-encoder does not read negation reliably and the rules correct exactly that. Other queries keep the order of
the cross-encoder. Without --xenc-model only the rules are applied (ablation).

    python scripts/hybrid.py --runs runs/setup2_aspects.run runs/dense.run --depth 1000 \
        --out runs/m3/p4_aspects_depth1000.run --name p4_aspects_depth1000
    python scripts/final_system.py --base runs/m3/p4_aspects_depth1000.run \
        --xenc-model cross-encoder/ms-marco-TinyBERT-L2-v2 --out runs/final.run --name final

--xenc-mode maxp scores passages instead of one text per listing (MaxP, Dai and Callan, SIGIR 2019): one passage
with the amenities and the description (the same budgets as the concatenated text) and one per review (the
--children best matching reviews, up to REVIEW_PASSAGE_CHARS each); the score of the listing is the highest
score of its passages. In the concatenated text the reviews share 700 characters, so the one review that answers
the query can be cut or diluted. Depth, number of reviews and the max were fixed before any run.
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
    AMENITY_CHARS, DESCRIPTION_CHARS, ELEVATOR_QUERY_RE, FIELDS, _focused_text, attach_children, load_cross_encoder,
    query_pattern, rank_documents, score_cross_encoder)

REVIEW_PASSAGE_CHARS = 700  # one review passage, the budget of all reviews in the concatenated text


def passages(doc, pattern):
    """The passages of a listing for MaxP: amenities and description, then each review."""
    amenities = [str(a) for a in (doc.get("amenities") or [])]
    if pattern is not None:
        amenities = [a for a in amenities if pattern.search(a)] + [a for a in amenities if not pattern.search(a)]
    listing = "\n".join([f"Amenities: {'; '.join(amenities)[:AMENITY_CHARS]}",
                         f"Description: {_focused_text(str(doc.get('description') or ''), pattern, DESCRIPTION_CHARS)}"])
    reviews = [str(r.get("comments_en") or "").strip() for r in (doc.get("top_reviews") or {}).get("docs", []) or []]
    return [listing] + [f"Review: {r[:REVIEW_PASSAGE_CHARS]}" for r in reviews if r]


def score_maxp(model, query_text, docs, depth):
    """The highest cross-encoder score among the passages of each of the top `depth` listings."""
    pattern = query_pattern(query_text)
    owners, pairs = [], []
    for index, doc in enumerate(docs[:depth]):
        for passage in passages(doc, pattern):
            owners.append(index)
            pairs.append((query_text, passage))
    order = sorted(range(len(pairs)), key=lambda i: len(pairs[i][1]))  # batches of similar length: less padding
    scores = [0.0] * len(pairs)
    for i, score in zip(order, model.predict([pairs[i] for i in order], batch_size=32, show_progress_bar=False)):
        scores[i] = float(score)
    best = [float("-inf")] * min(depth, len(docs))
    for owner, score in zip(owners, scores):
        best[owner] = max(best[owner], score)
    return best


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
           description_weight=0.60, xenc_mode="concat", log=lambda message: None):
    """The ranking of one query after the re-rankers: the cross-encoder on the top xenc_depth (if a model is
    given), then the elevator rules (if the query asks for an elevator). Other queries keep the order of ids."""
    elevator = ELEVATOR_QUERY_RE.search(query["query"]) is not None
    if not (elevator or model):
        return list(ids)
    # The rules read every listing; the cross-encoder only the top xenc_depth, and keeps the order of the rest, so
    # without the rules only those are fetched (reading the fields of all ~2000 fused listings took over a second)
    found = fetch(solr, core, ids if elevator else ids[:xenc_depth])
    docs = [found.get(docid, {"id": docid}) for docid in ids]
    if model:
        attach_children(solr, setup, query, docs[:xenc_depth], children)
        score = score_maxp if xenc_mode == "maxp" else score_cross_encoder
        scores = score(model, query["query"], docs, xenc_depth)
        docs = rank_documents(docs, "xenc", query["query"], amenity_weight=0.0, rules_weight=0.0,
                              description_weight=description_weight, xenc_weight=0.0,
                              xenc_depth=xenc_depth, cross_scores=scores)
        log(f"top {xenc_depth} reordered by the cross-encoder ({xenc_mode})")
    if elevator:
        docs = rank_documents(docs, "rules", query["query"], amenity_weight=0.0, rules_weight=rules_weight,
                              description_weight=description_weight, xenc_weight=0.0, xenc_depth=1)
        log(f"elevator query, {len(docs)} listings re-ranked by the rules")
    return [doc["id"] for doc in docs]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="runs/m3/p4_aspects_depth1000.run")
    ap.add_argument("--queries", default="scripts/queries", help="folder with the <qid>.setup2.json files")
    ap.add_argument("--out", default="runs/final.run")
    ap.add_argument("--name", default="final", help="run id written in the last column")
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    ap.add_argument("--core", default="airbnb_s2")
    ap.add_argument("--rules-weight", type=float, default=0.20)
    ap.add_argument("--description-weight", type=float, default=0.60)
    ap.add_argument("--xenc-model", help="cross-encoder that reorders the top --xenc-depth (default: none)")
    ap.add_argument("--xenc-depth", type=int, default=100)
    ap.add_argument("--children", type=int, default=10, help="reviews per listing read by the cross-encoder")
    ap.add_argument("--xenc-mode", choices=["concat", "maxp"], default="concat",
                    help="one text per listing, or the best of its passages (MaxP)")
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
                     description_weight=args.description_weight, xenc_mode=args.xenc_mode, log=lambda m: print(f"{qid}: {m}"))
        lines += [f"{qid} Q0 {docid} {rank} {len(ids) - rank + 1} {args.name}"
                  for rank, docid in enumerate(ids, 1)]
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
