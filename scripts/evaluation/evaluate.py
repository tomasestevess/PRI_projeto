"""Evaluates runs (the M2 setups, the M3 systems or the test queries) against the qrels.

Metrics (binary relevance; listings missing from the qrels count as not relevant). All of them except AUC and
judged@k are computed by trec_eval, through pytrec_eval (pip install pytrec_eval-terrier), which ranks each need by the
score column of the run. The definitions are:
  P@k, R@k   relevant listings among the first k / divided by the number of relevant listings
  nDCG@k     binary gain, log2 discount, normalised by the ideal ranking
  R-prec     precision at rank R (R = number of relevant listings)
  RR         reciprocal rank of the first relevant listing (MRR over the needs)
  AP / MAP   mean of the precision at the rank of each relevant listing (relevant listings that are not
             retrieved count as 0), and its mean over the needs
  PR / AUC   11-point interpolated precision-recall curve (recall 0, 0.1, ..., 1; trec_eval's iprec_at_recall) and
             its area (trapezoid rule; the only one computed here, not by trec_eval)
  judged@k   share of the first k listings that have a judgement. Below 1 means that P@k and nDCG@k are lower
             bounds, because unjudged listings were counted as not relevant.

The ranking evaluated is the rank column of the run, not its score: trec_eval gets -rank as the score, so a tie
of scores (frequent in the RRF runs) is broken as the run file breaks it, and not by docid. Every trec_eval value is
also compared with a small independent implementation (own_metrics); a warning is printed if they differ by more
than 1e-3. Also checks the inputs (duplicates in a run, needs without a run, two runs with the same name).

--cut N evaluates only the first N listings of every run, so runs of different lengths are compared on the same
depth (the RRF runs have at most 200 listings per need, setup 2 has 1000, and AP counts the relevant listings found
deep in the list). Report which depth was used.

The comparison is every run against the baseline (--baseline, default the first run): the difference per need in
P@k, nDCG@k and AP, and how many needs each system wins, ties or loses on AP. A difference of at most --tie (0.01,
the rule used to keep a component) is a tie. With 4 needs this is descriptive, not a significance test.

Usage: python scripts/evaluation/evaluate.py [--qrels evaluation/qrels.txt] [--runs runs/setup1.run runs/setup2.run]
                                  [--baseline setup2] [--cut 200] [--ks 10 20 50] [--latex] [--out evaluation]
       M3:   --runs runs/setup2.run runs/dense.run runs/hybrid.run runs/p4_aspects.run runs/setup2_aspects.run
             --baseline setup2 --out evaluation/m3
       test: --qrels evaluation/test/qrels.txt --runs runs/test/setup2.run ... --ks 10 --out evaluation/test
Writes <out>/metrics.csv (one row per run and need, plus "all" = mean over the needs), <out>/figures/ (PR curves,
PNG and PDF), <out>/comparison.csv and, with --latex, <out>/metrics.tex. Up to 8 runs per call (8 colours).
"""
import argparse
import csv
import math
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib
import pytrec_eval

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

QRELS = {}
RECALL = [i / 10 for i in range(11)]
# Categorical slots 1-8 of the reference palette, in fixed order: a run keeps its colour in every figure of a call.
# The line styles and markers are a second encoding, so the lines can be told apart without colour (and in print)
COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
STYLES = [("-", "o"), ("--", "s"), ("-.", "^"), (":", "D"), ("-", "v"), ("--", "P"), ("-.", "X"), (":", "*")]


def read_qrels(path):
    """Returns (relevant, judged): qid -> set of docids with rel > 0, and qid -> set of all judged docids."""
    relevant, judged = defaultdict(set), defaultdict(set)
    global QRELS
    QRELS = defaultdict(dict)
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) < 4:
            sys.exit(f"{path}:{n}: expected 'qid 0 docid rel', got {line!r}")
        qid, _, docid, rel = parts[:4]
        judged[qid].add(docid)
        QRELS[qid][docid] = max(int(rel), 0)
        if int(rel) > 0:
            relevant[qid].add(docid)
    return relevant, judged


def read_run(path, cut=None):
    """Returns (qid -> docids in rank order without duplicates, qid -> {docid: -rank} for trec_eval, duplicate rows
    dropped); with cut, only the first `cut` listings of each need."""
    rows = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            parts = line.split()
            if len(parts) < 6:
                sys.exit(f"{path}:{n}: expected 6 TREC columns, got {len(parts)}")
            rows.append(parts)
    ranked, seen, scores, dups = defaultdict(list), defaultdict(set), defaultdict(dict), 0
    # sort by rank, then by file order (sorted() is stable), so equal ranks keep the order of the file
    for qid, _, docid, rank, score, _ in sorted(rows, key=lambda r: (r[0], int(r[3]))):
        if docid in seen[qid]:
            dups += 1  # a duplicate would count one relevant listing twice and push AP and recall above 1
            continue
        if cut and len(ranked[qid]) >= cut:
            continue
        seen[qid].add(docid)
        ranked[qid].append(docid)
        scores[qid][docid] = -float(len(ranked[qid]))  # the rank decides the order, not the score
    return ranked, scores, dups


def own_metrics(ids, relevant, judged, ks):
    n_rel = len(relevant)
    hits, precisions, points, first = 0, [], [], None
    gains = []
    for i, d in enumerate(ids, 1):
        g = d in relevant
        gains.append(g)
        if g:
            hits += 1
            precisions.append(hits / i)
            first = first or i
        points.append((hits / n_rel, hits / i))
    ap = sum(precisions) / n_rel
    curve = [max((p for r, p in points if r >= level), default=0.0) for level in RECALL]
    auc = sum((curve[i] + curve[i + 1]) / 2 * 0.1 for i in range(10))
    m = {"ap": ap, "auc": auc, "rr": 1 / first if first else 0.0,
         "rprec": sum(gains[:n_rel]) / n_rel}
    for k in ks:
        top = gains[:k]
        m[f"p@{k}"] = sum(top) / k  # divided by k even when the run is shorter, as trec_eval does
        m[f"r@{k}"] = sum(top) / n_rel
        dcg = sum(1 / math.log2(i + 1) for i, g in enumerate(top, 1) if g)
        idcg = sum(1 / math.log2(i + 1) for i in range(1, min(n_rel, k) + 1))
        m[f"ndcg@{k}"] = dcg / idcg
        m[f"judged@{k}"] = sum(1 for d in ids[:k] if d in judged) / k
    return m, curve


def trec_metrics(run_scores, qrels_q, ks, qid):
    """Metrics of one need computed by trec_eval (pytrec_eval); same keys as own_metrics, plus the curve."""
    cut = ",".join(map(str, ks))
    ev = pytrec_eval.RelevanceEvaluator({qid: qrels_q}, {"map", "Rprec", "recip_rank", "iprec_at_recall",
                                                          f"P.{cut}", f"recall.{cut}", f"ndcg_cut.{cut}"})
    t = ev.evaluate({qid: run_scores} if run_scores else {qid: {"": 0.0}})[qid]
    m = {"ap": t["map"], "rr": t["recip_rank"], "rprec": t["Rprec"]}
    for k in ks:
        m[f"p@{k}"], m[f"r@{k}"], m[f"ndcg@{k}"] = t[f"P_{k}"], t[f"recall_{k}"], t[f"ndcg_cut_{k}"]
    return m, [t[f"iprec_at_recall_{r:.2f}"] for r in RECALL]


def evaluate(ids, scores, relevant, judged, qrels_q, ks, qid, label=""):
    own, own_curve = own_metrics(ids, relevant, judged, ks)
    m, curve = trec_metrics(scores, qrels_q, ks, qid)
    for k, v in m.items():
        if abs(v - own[k]) > 1e-3:
            print(f"warning: {label} {qid} {k}: trec_eval {v:.6f} differs from own implementation {own[k]:.6f}",
                  file=sys.stderr)
    if any(abs(a - b) > 1e-3 for a, b in zip(curve, own_curve)):
        print(f"warning: {label} {qid}: trec_eval interpolated precision differs from own implementation",
              file=sys.stderr)
    m["auc"] = sum((curve[i] + curve[i + 1]) / 2 * 0.1 for i in range(10))
    for k in ks:
        m[f"judged@{k}"] = own[f"judged@{k}"]
    return m, curve


def plot(curves, title, path):
    many = len(curves) > 4
    fig, ax = plt.subplots(figsize=(4.5, 4.2 if many else 3.4))
    for setup, curve in curves.items():
        i = ORDER[setup]
        ax.step(RECALL, curve, where="post", linestyle=STYLES[i][0], marker=STYLES[i][1], markersize=4,
                linewidth=1.5, color=COLORS[i], label=setup)
    ax.set(xlabel="Recall", ylabel="Interpolated precision", title=title, xlim=(0, 1), ylim=(0, 1.05))
    ax.grid(alpha=0.3)
    if many:  # below the plot, so it never covers the curves
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.2), ncol=2, fontsize=7, frameon=False)
    else:
        ax.legend()
    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(f"{path}.{ext}", dpi=200)
    plt.close(fig)


def mean_curve_of(curves, qids):
    return [sum(curves[q][i] for q in qids) / len(qids) for i in range(11)]


def write_latex(rows, setups, qids, ks, path):
    if len(setups) > 3:  # one row per run: AP of each need, MAP and P@k of the first cutoff
        return write_latex_long(rows, setups, qids, ks, path)
    cols = [f"p@{ks[-1]}", f"ndcg@{ks[-1]}", "ap"]
    names = {f"p@{ks[-1]}": f"P@{ks[-1]}", f"ndcg@{ks[-1]}": f"nDCG@{ks[-1]}", "ap": "AP"}
    lines = [r"\begin{tabular}{l" + "rrr" * len(setups) + "}", r"\toprule",
             "Need & " + " & ".join(rf"\multicolumn{{3}}{{c}}{{{s}}}" for s in setups) + r" \\",
             " & " + " & ".join(names[c] for _ in setups for c in cols) + r" \\", r"\midrule"]
    for qid in qids + ["all"]:
        by = {s: next(r for r in rows if r["setup"] == s and r["qid"] == qid) for s in setups}
        best = {c: max(by[s][c] for s in setups) for c in cols}
        cells = []
        for s in setups:
            for c in cols:
                v = f"{by[s][c]:.3f}"
                cells.append(rf"\textbf{{{v}}}" if by[s][c] == best[c] and len(setups) > 1 else v)
        label = "MAP" if qid == "all" else qid
        if qid == "all":
            lines.append(r"\midrule")
        lines.append(f"{label} & " + " & ".join(cells) + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_latex_long(rows, setups, qids, ks, path):
    get = {(r["setup"], r["qid"]): r for r in rows}
    cols = [(q, "ap", q) for q in qids] + [("all", "ap", "MAP"), ("all", f"p@{ks[0]}", f"P@{ks[0]}")]
    best = {c: max(get[(s, c[0])][c[1]] for s in setups) for c in cols}
    lines = [r"\begin{tabular}{l" + "r" * len(cols) + "}", r"\toprule",
             "Run & " + " & ".join(c[2] for c in cols) + r" \\", r"\midrule"]
    for s in setups:
        cells = []
        for c in cols:
            v = get[(s, c[0])][c[1]]
            cells.append(rf"\textbf{{{v:.3f}}}" if v == best[c] else f"{v:.3f}")
        lines.append(s.replace("_", r"\_") + " & " + " & ".join(cells) + r" \\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


ORDER = {}  # run name -> its slot of COLORS and STYLES (the order of --runs)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--qrels", default="evaluation/qrels.txt")
    ap.add_argument("--runs", nargs="+", default=["runs/setup1.run", "runs/setup2.run"])
    ap.add_argument("--ks", nargs="+", type=int, default=[10, 20, 50], help="cutoffs for P, R and nDCG")
    ap.add_argument("--out", default="evaluation", help="folder for metrics.csv, comparison.csv and figures/")
    ap.add_argument("--latex", action="store_true", help="also write metrics.tex (booktabs table for the report)")
    ap.add_argument("--baseline", help="run the others are compared with (name of its file without .run; default: "
                                       "the first run)")
    ap.add_argument("--cut", type=int, help="evaluate only the first N listings of every run")
    ap.add_argument("--tie", type=float, default=0.01, help="AP differences up to this are ties (default 0.01)")
    args = ap.parse_args()
    if len(args.runs) > len(COLORS):
        sys.exit(f"at most {len(COLORS)} runs per call (one colour each): split them, e.g. the ablation apart")
    ks = sorted(set(args.ks))

    relevant, judged = read_qrels(args.qrels)
    qids = sorted(q for q in relevant if relevant[q])
    if not qids:
        sys.exit(f"no relevant listings in {args.qrels}")
    for q in sorted(set(judged) - set(qids)):
        print(f"warning: {q} has judgements but no relevant listing, left out", file=sys.stderr)

    runs = {}
    for p in args.runs:
        if not Path(p).exists():
            sys.exit(f"{p} not found (run `make runs` first)")
        name = Path(p).stem
        if name in runs:
            sys.exit(f"two runs are named {name}: they would overwrite each other in the tables")
        run, run_scores, dups = read_run(p, args.cut)
        runs[name] = (run, run_scores)
        ORDER[name] = len(ORDER)
        if dups:
            print(f"warning: {p}: {dups} duplicate rows dropped (kept the best-ranked)", file=sys.stderr)
        for q in qids:
            if not run.get(q):
                print(f"warning: {p} has no results for {q}: all its metrics are 0", file=sys.stderr)
            elif len(run[q]) < max(ks):
                print(f"warning: {p}: {q} returned only {len(run[q])} listings (< {max(ks)})", file=sys.stderr)

    rows, curves = [], defaultdict(dict)  # curves[qid][setup]
    for setup, (run, run_scores) in runs.items():
        per_q = []
        for qid in qids:
            m, curve = evaluate(run.get(qid, []), run_scores.get(qid, {}), relevant[qid], judged[qid],
                                QRELS[qid], ks, qid, setup)
            row = {"setup": setup, "qid": qid, "relevant": len(relevant[qid]), **m,
                   **{f"p@r{r:.1f}": v for r, v in zip(RECALL, curve)}}
            rows.append(row)
            per_q.append(row)
            curves[qid][setup] = curve
        mc = mean_curve_of({q: curves[q][setup] for q in qids}, qids)
        mean = {k: sum(r[k] for r in per_q) / len(per_q) for k in per_q[0] if k not in ("setup", "qid", "relevant")}
        # AUC of the mean curve (as before), not the mean of the per-need AUCs; they are equal up to rounding
        mean["auc"] = sum((mc[i] + mc[i + 1]) / 2 * 0.1 for i in range(10))
        mean.update({f"p@r{r:.1f}": v for r, v in zip(RECALL, mc)})
        rows.append({"setup": setup, "qid": "all", "relevant": sum(len(relevant[q]) for q in qids), **mean})
        curves["mean"][setup] = mc

    out = Path(args.out)
    (out / "figures").mkdir(parents=True, exist_ok=True)
    first = ["setup", "qid", "relevant", f"p@{ks[-1]}", "ap", "auc"]  # same leading columns as before
    fields = first + [k for k in rows[0] if k not in first]
    with open(out / "metrics.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
    for qid in qids:
        plot(curves[qid], qid, out / "figures" / f"pr_{qid}")
    plot(curves["mean"], "Mean over the information needs", out / "figures" / "pr_mean")

    setups = list(runs)
    get = lambda s, q, k: next(r[k] for r in rows if r["setup"] == s and r["qid"] == q)  # noqa: E731
    kk = ks[-1]
    head = ["need", "rel"] + [f"{s}:{m}" for s in setups for m in (f"P@{kk}", f"nDCG@{kk}", "AP")]
    print("  ".join(f"{h:>14}" if i > 0 else f"{h:6}" for i, h in enumerate(head)))
    for qid in qids + ["all"]:
        vals = [f"{get(s, qid, k):14.3f}" for s in setups for k in (f"p@{kk}", f"ndcg@{kk}", "ap")]
        print(f"{'MAP' if qid == 'all' else qid:6}  {get(setups[0], qid, 'relevant'):>14}  " + "  ".join(vals))
    print("\nother metrics (mean over the needs):")
    for s in setups:
        print(f"  {s}: " + "  ".join(f"{k}={get(s, 'all', k):.3f}" for k in
                                       [f"p@{k}" for k in ks[:-1]] + [f"r@{k}" for k in ks] +
                                       [f"ndcg@{k}" for k in ks[:-1]] + ["rprec", "rr", "auc"]))
    low = [(s, q, k) for s in setups for q in qids for k in ks if get(s, q, f"judged@{k}") < 1]
    if low:
        print("\nwarning: some listings in the top-k have no judgement (counted as not relevant); P@k and nDCG@k are "
              "lower bounds:")
        for s in setups:
            print(f"  {s}: " + "  ".join(f"{q}@{k}={get(s, q, f'judged@{k}'):.2f}" for q in qids for k in ks
                                          if get(s, q, f"judged@{k}") < 1))

    base = args.baseline or setups[0]
    if base not in runs:
        sys.exit(f"baseline {base} is not one of the runs {setups}")
    if len(setups) >= 2:
        comp = []
        print(f"\nagainst {base} (AP; a difference of at most {args.tie} is a tie). With so few needs this is "
              "descriptive, not a significance test:")
        for b in setups:
            if b == base:
                continue
            diff = {q: get(b, q, "ap") - get(base, q, "ap") for q in qids}
            wins, losses = sum(d > args.tie for d in diff.values()), sum(d < -args.tie for d in diff.values())
            for qid in qids + ["all"]:
                comp.append({"run": b, "baseline": base, "qid": qid,
                             **{f"{m}_diff": round(get(b, qid, m) - get(base, qid, m), 4)
                                for m in (f"p@{kk}", f"ndcg@{kk}", "ap")},
                             "outcome": "" if qid == "all" else
                             "win" if diff[qid] > args.tie else "loss" if diff[qid] < -args.tie else "tie"})
            print(f"  {b}: " + "  ".join(f"{q}={d:+.3f}" for q, d in diff.items()) +
                  f"  -> {wins} wins, {len(qids) - wins - losses} ties, {losses} losses; "
                  f"MAP {get(b, 'all', 'ap') - get(base, 'all', 'ap'):+.3f}")
        with open(out / "comparison.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(comp[0]))
            w.writeheader()
            w.writerows(comp)

    if args.latex:
        write_latex(rows, setups, qids, ks, out / "metrics.tex")
    print(f"\nwrote {out / 'metrics.csv'}, {out / 'comparison.csv'} and {out / 'figures'}/pr_*.png|pdf"
          + (f", {out / 'metrics.tex'}" if args.latex else ""))


if __name__ == "__main__":
    main()