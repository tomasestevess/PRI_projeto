"""Hybrid run by Reciprocal Rank Fusion (RRF) of two or more runs: hybrid (setup 2 + dense) and p4_aspects,
the full P4 (setup 2 with the aspect signals + dense), as in 00b pipeline 11 and the neural IR slide 56.

For each query, a listing gets the sum over the runs of 1 / (k + rank), where rank is its position in that run
(from 1); a run that does not have it adds nothing. RRF uses only the ranks, so the scores of the runs, which are on
different scales (BM25 against cosine), never need to be normalised. k = 60 is the value of the paper that proposed
RRF (Cormack, Clarke and Buettcher, SIGIR 2009), fixed before any evaluation; a larger k gives the lower ranks more
weight. Only the top 100 of each run are fused (depth 100, also fixed before any evaluation), so a fused run has at
most 200 listings per query. Ties are broken by the best rank in any run, then by the docid, so the output does not
depend on the order of the lines. Other values of k and of the depth are only for the ablation study.

Usage: python scripts/hybrid.py --runs runs/setup2.run runs/dense.run --out runs/hybrid.run --name hybrid
       python scripts/hybrid.py --runs runs/setup2_aspects.run runs/dense.run --out runs/p4_aspects.run --name p4_aspects
Options: --k 60, --depth 100 (ranks of each run that are read), --limit 1000 (results written per query).
"""
import argparse
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read_ranks(path):
    """query id -> [docid] in rank order (the rank column, then the order of the file)."""
    rows = defaultdict(list)
    for n, line in enumerate((ROOT / path).read_text(encoding="utf-8").splitlines()):
        if line.strip():
            qid, _, docid, rank, _, _ = line.split()
            rows[qid].append((int(rank), n, docid))
    ranked = {}
    for qid, entries in rows.items():
        seen, ranked[qid] = set(), []
        for _, _, docid in sorted(entries):
            if docid not in seen:
                seen.add(docid)
                ranked[qid].append(docid)
    return ranked


def rrf(lists, k, depth):
    """The fused ranking of one query: [(docid, score)], best first."""
    score, best = defaultdict(float), {}
    for docs in lists:
        for rank, docid in enumerate(docs[:depth], 1):
            score[docid] += 1 / (k + rank)
            best[docid] = min(best.get(docid, rank), rank)
    return sorted(score.items(), key=lambda x: (-x[1], best[x[0]], x[0]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", nargs="+", required=True, help="two or more TREC run files")
    ap.add_argument("--out", required=True)
    ap.add_argument("--name", required=True, help="run id written in the last column")
    ap.add_argument("--k", type=float, default=60)
    ap.add_argument("--depth", type=int, default=100)
    ap.add_argument("--limit", type=int, default=1000)
    args = ap.parse_args()
    if len(args.runs) < 2:
        raise SystemExit("RRF needs two or more runs")

    runs = [read_ranks(p) for p in args.runs]
    qids = set().union(*runs)
    lines = []
    for qid in sorted(qids):
        missing = [p for p, r in zip(args.runs, runs) if qid not in r]
        if missing:
            raise SystemExit(f"{qid} is not in {', '.join(missing)}: the runs must have the same queries")
        fused = rrf([r[qid] for r in runs], args.k, args.depth)[:args.limit]
        lines += [f"{qid} Q0 {docid} {rank} {score:.6f} {args.name}" for rank, (docid, score) in enumerate(fused, 1)]
        both = len(set.intersection(*(set(r[qid][:args.depth]) for r in runs)))
        print(f"{qid}: {len(fused)} results; {both} listings in every run")

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({len(lines)} lines)")


if __name__ == "__main__":
    main()
