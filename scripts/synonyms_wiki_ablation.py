"""P2: synonyms and Wikipedia in English. Compares the variants of p2_synonyms on the four information needs.

p2_synonyms (configs/p2_synonyms.json, core airbnb_p2) is setup 2 with two additions, tested alone and together:
  synonyms   English synonyms (SYNONYMS in solr_analysis.py) applied to the query, e.g. "elevator" also finds "lift".
             They are on the query side only, so they are switched on and off without reindexing: the script defines
             the text field types of p2_synonyms without them, runs the variants, then with them.
  wiki       which Wikipedia text the POI query searches: `pt` the original (wikipedia_text, Portuguese analyser,
             as in setup 2), `en` the translation (wikipedia_text_en, English analyser, scripts/translate_wikipedia.py)
             or `both`. Only the qf of poi_text changes.
The variant without synonyms and with `pt` is setup 2 on the core of p2_synonyms, the reference of the comparison. Every
variant uses the query files of setup 2 (scripts/queries/inN.setup2.json) and is applied the same way to every need.
At the end the core is left as configs/p2_synonyms.json defines it.

Metrics (trec_metrics in evaluate.py, on evaluation/qrels.txt; listings without a judgement count as not relevant):
  ap, p10, p50   as in evaluate.py
  ap_judged      AP of the run without its unjudged listings: if it ranks the variants differently from ap, the
                 difference may come from missing judgements
  judged50       share of the top 50 with a judgement
  new50          listings of the top 50 that are not in the top 50 of the reference variant

Writes evaluation/p2/ablation.csv (one row per variant and need, plus "all" = mean over the needs) and runs/p2/*.run.
The top 50 of the runs have listings that nobody judged: `make pool-p2` puts them in evaluation/p2/pool.csv, to be
judged with `make judge RATER=A ARGS="--independent --pool evaluation/p2/pool.csv --setup configs/p2_synonyms.json"`;
then `make qrels` and run this again.

Usage: python scripts/synonyms_wiki_ablation.py [--setup configs/p2_synonyms.json] [--qrels evaluation/qrels.txt]
"""
import argparse
import copy
import csv
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.evaluation import evaluate  # noqa: E402
from scripts.solr.solr_analysis import define_analysis  # noqa: E402
from scripts.solr.solr_query import run  # noqa: E402
from scripts.evaluation.tie_ablation import QUERY_IDS  # noqa: E402

POI_TEXT = "{{!edismax qf='poi_name^2 wikipedia_title^2 {fields}' tie=0.1 v=$user_q}}"
WIKI = {"pt": "wikipedia_text", "en": "wikipedia_text_en", "both": "wikipedia_text wikipedia_text_en"}
REFERENCE = ("off", "pt")


def without_synonyms(analysis):
    out = copy.deepcopy(analysis)
    for spec in out:
        spec.pop("synonyms", None)
    return out


def set_synonyms(solr, config, on):
    if on:
        define_analysis(solr, config["analysis"], config["synonyms"])
    else:
        define_analysis(solr, without_synonyms(config["analysis"]), [])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--setup", default="configs/p2_synonyms.json")
    ap.add_argument("--queries", default="setup2", help="query files used: scripts/queries/inN.<this>.json")
    ap.add_argument("--qrels", default="evaluation/qrels.txt")
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    ap.add_argument("--out", default="evaluation/p2/ablation.csv")
    args = ap.parse_args()

    config = json.loads((ROOT / args.setup).read_text(encoding="utf-8"))
    solr = args.solr.rstrip("/")
    core = f"{solr}/{config['core']}"
    evaluate.read_qrels(ROOT / args.qrels)
    qrels = evaluate.QRELS
    queries = {qid: json.loads((ROOT / "scripts/queries" / f"{qid.lower()}.{args.queries}.json")
                               .read_text(encoding="utf-8")) for qid in QUERY_IDS}
    rundir = ROOT / "runs" / "p2"
    rundir.mkdir(parents=True, exist_ok=True)

    results = {}  # (syn, wiki) -> qid -> ranked docs
    try:
        for syn in ("off", "on"):
            set_synonyms(core, config, syn == "on")
            for wiki, fields in WIKI.items():
                config["query"]["params"]["poi_text"] = POI_TEXT.format(fields=fields)
                results[(syn, wiki)] = {qid: run(solr, config, {**queries[qid], "fields": "id,score"})["docs"]
                                        for qid in QUERY_IDS}
    finally:  # leave the core as the setup defines it
        set_synonyms(core, config, bool(config["synonyms"]))

    ref_top = {qid: {d["id"] for d in results[REFERENCE][qid][:50]} for qid in QUERY_IDS}
    rows, unjudged = [], {qid: set() for qid in QUERY_IDS}
    for (syn, wiki), by_qid in results.items():
        name, lines, mine = f"{config['setup']}.syn-{syn}.wiki-{wiki}", [], []
        for qid in QUERY_IDS:
            docs = by_qid[qid]
            lines += [f"{qid} Q0 {d['id']} {i} {d['score']:.6f} {name}" for i, d in enumerate(docs, 1)]
            scores = {d["id"]: round(d["score"], 6) for d in docs}
            m, _ = evaluate.trec_metrics(scores, qrels[qid], [10, 50], qid)
            cond, _ = evaluate.trec_metrics({d: s for d, s in scores.items() if d in qrels[qid]}, qrels[qid],
                                            [10, 50], qid)
            top = [d["id"] for d in docs[:50]]
            missing = [d for d in top if d not in qrels[qid]]
            unjudged[qid].update(missing)
            mine.append({"synonyms": syn, "wiki": wiki, "qid": qid, "ap": m["ap"], "p10": m["p@10"],
                         "p50": m["p@50"], "ap_judged": cond["ap"], "judged50": 1 - len(missing) / 50,
                         "new50": len(set(top) - ref_top[qid])})
        mine.append({"synonyms": syn, "wiki": wiki, "qid": "all",
                     **{k: statistics.mean(r[k] for r in mine) for k in list(mine[0])[3:]}})
        rows += mine
        (rundir / f"{name}.run").write_text("\n".join(lines) + "\n", encoding="utf-8")

    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows({k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()} for r in rows)

    print("synonyms  wiki    MAP  MAP judged   P@10   P@50  judged@50  new@50   "
          + "  ".join(f"AP {q} P@50" for q in QUERY_IDS))
    for r in rows:
        if r["qid"] != "all":
            continue
        per = {x["qid"]: x for x in rows if (x["synonyms"], x["wiki"]) == (r["synonyms"], r["wiki"])}
        mark = "  <- reference (setup 2)" if (r["synonyms"], r["wiki"]) == REFERENCE else ""
        print(f"{r['synonyms']:>8}  {r['wiki']:<4}  {r['ap']:.3f}  {r['ap_judged']:10.3f}  {r['p10']:.3f}  "
              f"{r['p50']:.3f}  {r['judged50']:9.3f}  {r['new50']:6.1f}   "
              + "  ".join(f"{per[q]['ap']:.3f} {per[q]['p50']:.2f}" for q in QUERY_IDS) + mark)
    print("\ntop-50 listings without a judgement:", {q: len(s) for q, s in unjudged.items()})
    print(f"wrote {args.out} and runs/p2/")


if __name__ == "__main__":
    main()
