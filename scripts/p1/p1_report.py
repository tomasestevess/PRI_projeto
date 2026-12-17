"""Summarise the P1 ablation into one CSV and one Markdown table.

Inputs are the outputs of the P1 evaluation workflow:
  evaluation/p1/metrics.csv          (scripts/evaluation/evaluate.py)
  evaluation/p1_latency.csv          (scripts/p1/p1_experiment.py)
  evaluation/p1_top50_signals.csv    (scripts/p1/p1_experiment.py)

The summary reports IN4 AP, MAP over all evaluated needs, their deltas against
p1-baseline (or the first P1 run if p1-baseline is absent), the independent top-50
negation audit for IN4, and median query latency. The setup2 reference stays in
metrics.csv/comparison.csv but is not a P1 variant row here. The `map_gain_above_0.01`
column just flags the proposal's descriptive decision rule; with only four needs it is
not a significance test.
"""
import argparse
import csv
import statistics
import sys
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as input_file:
        return list(csv.DictReader(input_file))


def number(value: object, default: float = float("nan")) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def fmt(value: float, digits: int = 3) -> str:
    return "n/a" if value != value else f"{value:.{digits}f}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metrics", default="evaluation/p1/metrics.csv")
    parser.add_argument("--latency", default="evaluation/p1_latency.csv")
    parser.add_argument("--signals", default="evaluation/p1_top50_signals.csv")
    parser.add_argument("--out", default="evaluation/p1_summary.csv")
    parser.add_argument("--markdown", default="evaluation/p1_summary.md")
    parser.add_argument("--min-map-gain", type=float, default=0.01)
    args = parser.parse_args()

    metrics = read_csv(Path(args.metrics))
    latencies = read_csv(Path(args.latency))
    signals = read_csv(Path(args.signals))
    if not metrics:
        sys.exit(f"{args.metrics} not found or empty; run scripts/evaluation/evaluate.py first")

    all_setups: list[str] = []
    for row in metrics:
        setup = row.get("setup", "")
        if setup and setup not in all_setups:
            all_setups.append(setup)
    p1_setups = [setup for setup in all_setups if setup.startswith("p1-")]
    setups = p1_setups or all_setups
    baseline = "p1-baseline" if "p1-baseline" in setups else setups[0]

    def metric(setup: str, qid: str, key: str) -> float:
        for row in metrics:
            if row.get("setup") == setup and row.get("qid") == qid:
                return number(row.get(key))
        return float("nan")

    def median_time(variant: str, key: str) -> float:
        values = [
            number(row.get(key))
            for row in latencies
            if row.get("variant") == variant
            and number(row.get(key)) == number(row.get(key))
        ]
        return statistics.median(values) if values else float("nan")

    def signal(variant: str, qid: str, key: str) -> float:
        for row in signals:
            if row.get("variant") == variant and row.get("qid") == qid:
                return number(row.get(key))
        return float("nan")

    def count(value: float) -> int | str:
        return "" if value != value else int(value)

    def variant_of(setup: str) -> str:
        return setup[len("p1-"):] if setup.startswith("p1-") else setup

    base_map = metric(baseline, "all", "ap")
    base_in4 = metric(baseline, "IN4", "ap")
    rows: list[dict[str, object]] = []
    for setup in setups:
        variant = variant_of(setup)
        map_score = metric(setup, "all", "ap")
        in4_ap = metric(setup, "IN4", "ap")
        delta_map = map_score - base_map
        rows.append({
            "run": setup,
            "variant": variant,
            "in4_ap": round(in4_ap, 4),
            "delta_in4_ap_vs_baseline": round(in4_ap - base_in4, 4),
            "map": round(map_score, 4),
            "delta_map_vs_baseline": round(delta_map, 4),
            "top50_audit_negated_in4": count(
                signal(variant, "IN4", "top50_audit_negated_either")
            ),
            "top50_audit_negated_desc_in4": count(
                signal(variant, "IN4", "top50_audit_negated_description")
            ),
            "top50_audit_negated_reviews_in4": count(
                signal(variant, "IN4", "top50_audit_negated_reviews")
            ),
            "top50_rule_negated_in4": count(
                signal(variant, "IN4", "top50_rule_negated_either")
            ),
            "median_solr_ms": round(median_time(variant, "solr_ms"), 2),
            "median_rerank_ms": round(median_time(variant, "rerank_ms"), 2),
            "median_total_ms": round(median_time(variant, "total_ms"), 2),
            "map_gain_above_threshold": int(delta_map > args.min_map_gain),
        })

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    markdown = Path(args.markdown)
    markdown.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# P1 ablation summary",
        "",
        f"Baseline: `{baseline}`. MAP is the mean AP over the needs in `{args.metrics}`.",
        "Audit neg@50 is the independent surface detector in `scripts/p1/negation_audit.py`,",
        "not the indexed rule score; the rule detector count is shown separately.",
        f"The last column flags a MAP gain over the baseline above {args.min_map_gain:.2f}.",
        "",
        "| Run | IN4 AP | Δ IN4 AP | MAP | Δ MAP | Audit neg@50 (IN4) | Desc | Reviews | Rule neg@50 | Median ms | Rerank ms | MAP gain > "
        f"{args.min_map_gain:.2f} |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|",
    ]
    for row in rows:
        lines.append(
            "| {run} | {in4_ap} | {delta_in4_ap_vs_baseline:+.3f} | {map} | "
            "{delta_map_vs_baseline:+.3f} | {top50_audit_negated_in4} | "
            "{top50_audit_negated_desc_in4} | {top50_audit_negated_reviews_in4} | "
            "{top50_rule_negated_in4} | {median_total_ms} | {median_rerank_ms} | {flag} |".format(
                flag="yes" if row["map_gain_above_threshold"] else "no",
                **row,
            )
        )
    lines.append("")
    markdown.write_text("\n".join(lines), encoding="utf-8")

    print(f"wrote {out} and {markdown}")
    for row in rows:
        audit = row["top50_audit_negated_in4"]
        print(
            f"{row['run']:<16} IN4 AP={fmt(float(row['in4_ap']))} "
            f"MAP={fmt(float(row['map']))} "
            f"dMAP={float(row['delta_map_vs_baseline']):+.3f} "
            f"audit@50={audit if audit != '' else 'n/a'} "
            f"median={fmt(float(row['median_total_ms']), 1)} ms"
        )


if __name__ == "__main__":
    main()
