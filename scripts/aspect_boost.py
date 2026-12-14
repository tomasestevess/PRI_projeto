"""Applies the aspect signals (P4) to a run: the lexical part of P4, "setup 2 + aspects".

For each query, scripts/query_aspects.py finds the aspects it asks for. If it asks for none, its lines are copied
unchanged, so it is ranked exactly as in the input run. Otherwise each listing's score becomes
    score * (1 + w * signal)
where signal is the listing's aspect signal from data/processed/aspects.csv (from 0 to 1; with two or more aspects,
their mean; 0 for a listing without reviews or not in the file) and w is boost_weight of configs/aspects.json (0.5,
fixed before any run). The listings are then sorted again by the new score, ties in their original order.

The boost only reorders the listings that the run already has: it is a multiplicative boost on the matches, as
Solr's boost parameter would be, so it cannot bring in a listing that the query did not retrieve.

Usage: python scripts/aspect_boost.py [--run runs/setup2.run] [--queries "scripts/queries/in*.setup2.json"]
                                      [--out runs/aspects/setup2_aspects.run]
The query id of each query file is the start of its name (in1.setup2.json -> IN1), as in the run files. The test
queries are a separate set: pass their folder with --queries and an --out of their own.
"""
import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

from query_aspects import detect, load_aspects

ROOT = Path(__file__).resolve().parent.parent


def read_signals(path, fields):
    """listing id (as in the runs, "listing_<id>") -> {field: signal}."""
    with open(path, encoding="utf-8", newline="") as f:
        return {f"listing_{row['id']}": {k: float(row[k]) for k in fields} for row in csv.DictReader(f)}


def read_queries(pattern):
    """query id -> query text, from the query files that match the pattern."""
    files = sorted(ROOT.glob(pattern))
    if not files:
        raise SystemExit(f"no query files match {pattern}")
    return {p.name.split(".")[0].upper(): json.loads(p.read_text(encoding="utf-8"))["query"] for p in files}


def read_run(path):
    """query id -> [(docid, score)] in rank order, and the run id."""
    lines, run_id = {}, None
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            qid, _, docid, rank, score, run_id = line.split()
            lines.setdefault(qid, []).append((int(rank), docid, float(score)))
    return {qid: [(d, s) for _, d, s in sorted(rows)] for qid, rows in lines.items()}, run_id


def boost(ranked, fields, signals, weight):
    """The listings of one query with the boosted score, best first. Returns them and how many have no signal."""
    missing = 0
    scored = []
    for position, (docid, score) in enumerate(ranked):
        if docid in signals:
            signal = statistics.mean(signals[docid][f] for f in fields)
        else:
            signal, missing = 0.0, missing + 1
        scored.append((score * (1 + weight * signal), position, docid))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [(docid, score) for score, _, docid in scored], missing


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="runs/setup2.run")
    ap.add_argument("--queries", default="scripts/queries/in*.setup2.json", help="glob of the query files, from the root")
    ap.add_argument("--config", default="configs/aspects.json")
    ap.add_argument("--signals", default="data/processed/aspects.csv")
    ap.add_argument("--out", default="runs/aspects/setup2_aspects.run")
    args = ap.parse_args()

    config = json.loads((ROOT / args.config).read_text(encoding="utf-8"))
    aspects, weight = load_aspects(ROOT / args.config), config["boost_weight"]
    signals = read_signals(ROOT / args.signals, [spec["field"] for spec in aspects.values()])
    queries = read_queries(args.queries)
    runs, run_id = read_run(ROOT / args.run)
    if missing := sorted(set(runs) - set(queries)):
        raise SystemExit(f"no query file for {', '.join(missing)} (use --queries)")
    out_id = f"{run_id}_aspects"

    lines = []
    for qid, ranked in sorted(runs.items()):
        found = detect(queries[qid], aspects)
        if found:
            ranked, no_signal = boost(ranked, [aspects[a]["field"] for a in found], signals, weight)
            before = [d for d, _ in runs[qid][:10]]
            stayed = len(set(before) & {d for d, _ in ranked[:10]})
            print(f"{qid}: {', '.join(found)}; {10 - stayed} of the top 10 replaced; "
                  f"{no_signal} of {len(ranked)} listings without a signal  ({queries[qid]})")
        else:
            print(f"{qid}: no aspect, unchanged  ({queries[qid]})")
        lines += [f"{qid} Q0 {docid} {rank} {score:.6f} {out_id}" for rank, (docid, score) in enumerate(ranked, 1)]

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({len(lines)} lines)")


if __name__ == "__main__":
    main()
