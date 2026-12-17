"""Qrels of the P3 queries with a 1 km radius (sensitivity analysis of docs/p3-relevance-criteria.md): the listings
judged 0 with "NM" in the notes (near misses: only the distance fails, and it is under 1 km) count as relevant.

Usage: python scripts/p3/qrels_1km.py   reads evaluation/p3/judgements_*.csv and qrels.txt, writes qrels_1km.txt
"""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "evaluation" / "p3"


def main():
    near_miss = set()
    for path in FOLDER.glob("judgements_*.csv"):
        with open(path, encoding="utf-8") as f:
            near_miss |= {(r["qid"], r["docid"]) for r in csv.DictReader(f) if "NM" in r["note"]}
    lines = []
    for line in (FOLDER / "qrels.txt").read_text(encoding="utf-8").splitlines():
        qid, zero, docid, rel = line.split()
        lines.append(f"{qid} {zero} {docid} {1 if (qid, docid) in near_miss else rel}")
    (FOLDER / "qrels_1km.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote evaluation/p3/qrels_1km.txt: {len(near_miss)} near misses count as relevant")


if __name__ == "__main__":
    main()
