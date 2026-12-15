"""Effect of the new qrels on the M2 setups: the same runs, measured with the M2 qrels and with the current ones.

The M2 qrels (evaluation/qrels_m2.txt, from evaluation/pool.csv) are frozen with the M2 metrics
(evaluation/metrics.csv). The current qrels (evaluation/qrels.txt) add the listings of the P2 and M3 pools, so
there are more relevant listings per need and the AP of the same run goes down: the M3 systems found relevant
listings that setups 1 and 2 do not rank high. P@k barely moves, as the top of the M2 runs was already judged.

Reads evaluation/metrics.csv (M2 qrels) and evaluation/m3/metrics.csv (current qrels; make evaluate writes it) and
writes evaluation/m3/qrels_change.csv: one row per setup and need, plus "all".

Usage: python scripts/qrels_change.py
"""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
M2 = ROOT / "evaluation/metrics.csv"
M3 = ROOT / "evaluation/m3/metrics.csv"
OUT = ROOT / "evaluation/m3/qrels_change.csv"
SETUPS = ("setup1", "setup2")
METRICS = ("ap", "p@10", "p@50")


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return {(r["setup"], r["qid"]): r for r in csv.DictReader(f) if r["setup"] in SETUPS}


def main():
    m2, m3 = read(M2), read(M3)
    header = ["setup", "qid", "relevant_m2", "relevant_now"]
    for m in METRICS:
        header += [f"{m}_m2", f"{m}_now", f"{m}_diff"]
    rows = []
    for key in sorted(m2):
        a, b = m2[key], m3[key]
        row = list(key) + [a["relevant"], b["relevant"]]
        for m in METRICS:
            row += [a[m], b[m], round(float(b[m]) - float(a[m]), 4)]
        rows.append(row)
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    for r in rows:
        if r[1] == "all":
            print(f"{r[0]}: relevant {r[2]} -> {r[3]}, MAP {r[4]} -> {r[5]} ({r[6]:+}), P@50 {r[10]} -> {r[11]}")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
