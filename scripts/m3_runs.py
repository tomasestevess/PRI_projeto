"""The runs of the M3 variants that Solr computes (P4 and the native hybrids), with the latency of each query.

Every variant changes only the query of a setup; the index is the same (setup 2: reviews, POIs, the e5 vector and
the aspect signals; dense: the e5 and MiniLM vectors). Systems:

  setup2           the setup 2 query again, to confirm that the reindex with vectors and signals leaves it unchanged
                   (the same listings with the same scores as runs/setup2.run) and to time it
  dense            the dense query again, only to time it
  setup2_aspects   lexical part of P4 (00b, pipeline 15): if the query asks for an aspect (scripts/query_aspects.py),
                   q = {!boost b=1+w*signal v=<setup 2 q>}, so each score is multiplied by 1 + w * signal, with the
                   signal field of the aspect (from -1 to 1; the mean with two aspects) and w = boost_weight of
                   configs/aspects.json (0.5, fixed before any run). Without an aspect the query is setup 2's
  setup2_aspects_praise, setup2_aspects_raw
                   ablation of the signal: praise only (no complaints), and without smoothing
  setup2_aspect_word
                   ablation: the reviews searched for the aspect words of the query only (no signal)
  setup2_rating    ablation: the boost with the Airbnb rating of the aspect (check-in, cleanliness) instead of the
                   signal
  setup2_reviews15 ablation: setup 2 with weight 1.5 on the reviews instead of 0.5, without signal
  dense_minilm     ablation of the model: dense with all-MiniLM-L6-v2 (tutorial 7) instead of multilingual e5
  setup2_rerank    re-ranking (00b, pipeline 12; neural IR slide 64): the top 100 of setup 2 reordered by the cosine
                   of the e5 vectors, rq={!rerank reRankQuery=$vq reRankDocs=100 reRankOperator=replace}, with the
                   exact cosine of the vectorSimilarity function; ranks 101+ stay as in setup 2 (in the run file the top 100 get
                   the score of rank 101 added, so the scores follow that order)
  setup2_minmax    score fusion (pipeline 11; slide 56): the union of the top 100 of setup 2 and of the knn search,
                   each score min-max normalised over its own top 100 and summed with weight alpha = 0.5 each, in a
                   single Solr query: q={!bool filter=<union> must=<function>}. A first request per part reads its
                   highest and lowest score. A listing outside a part's top 100 gets 0 from that part, and listings
                   with 0 in both are left out, so the run has at most 200 listings, as RRF with depth 100

RRF (hybrid, p4_aspects and the ablation of k) uses the runs and is in scripts/hybrid.py.

Latency: the time of each query from the request to the parsed answer, the encoding of the query vector included
(the models are loaded first), one request per query in the order of the files. Written to evaluation/latency.csv;
for the RRF systems add the times of their two runs (the fusion takes under a millisecond). These are single
requests, the first one with cold caches; scripts/latency.py repeats every system and gives the medians.

Usage: python scripts/m3_runs.py [--queries "scripts/queries/in*.{setup}.json"] [--out runs] [--only NAME ...]
The query id of each file is the start of its name, as in the other runs. The test queries are a separate set: give
their own --queries and --out (and --latency).
"""
import argparse
import copy
import csv
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.query_aspects import detect, fold, load_aspects  # noqa: E402
from scripts.solr.solr_query import run, vector_params  # noqa: E402
DEPTH = 100  # candidates per part in the fused variants, as the RRF depth (fixed before any run)
ALPHA = 0.5  # weight of the lexical part in the min-max fusion (fixed before any run)
# Airbnb ratings (1 to 5) of the aspects that have one, for the ablation against the signal
RATINGS = {"checkin": "review_scores_checkin", "clean": "review_scores_cleanliness"}
KNN = "{!knn f=vector topK=%d efSearchScaleFactor=4 preFilter=$fq v=$query_vector}" % DEPTH
# Runs written in the top folder (the systems of the report); the others go to <out>/m3/
MAIN = {"setup2_aspects"}


def load(name):
    return json.loads((ROOT / "configs" / f"{name}.json").read_text(encoding="utf-8"))


def boost_function(fields, weight):
    """1 + w * signal, the signal being the field or the mean of the fields."""
    signal = f"field({fields[0]})" if len(fields) == 1 else \
        f"div(sum({','.join(f'field({f})' for f in fields)}),{len(fields)})"
    return f"sum(1,product({weight:g},{signal}))"


def aspects_variant(suffix):
    aspects = load_aspects()
    weight = json.loads((ROOT / "configs" / "aspects.json").read_text(encoding="utf-8"))["boost_weight"]

    def make(config, query):
        found = detect(query["query"], aspects)
        if not found:
            return config, None
        params = config["query"]["params"]
        params["lexical_q"] = params["q"]
        params["aspect_boost"] = boost_function([aspects[a]["field"] + suffix for a in found], weight)
        params["q"] = "{!boost b=$aspect_boost v=$lexical_q}"
        return config, ", ".join(found)
    return make


def aspect_words(text, aspects, found):
    """The words of the query that name the aspects it asks for ("easy self check-in for a late arrival" ->
    "self check-in late arrival")."""
    folded = fold(text)
    return " ".join(m[0] for name in found for m in re.finditer(aspects[name]["query"], folded, re.I))


def aspect_word_variant():
    """Ablation: the reviews are searched for the aspect words only, instead of the whole query, and no signal is
    used. If this is as good as setup2_aspects, the share of reviews adds nothing to a plain search of the word."""
    aspects = load_aspects()

    def make(config, query):
        found = detect(query["query"], aspects)
        if not found:
            return config, None
        params = config["query"]["params"]
        params["aspect_words"] = aspect_words(query["query"], aspects, found)
        params["review_q"] = params["review_q"].replace("v=$user_q", "v=$aspect_words")
        return config, f"{', '.join(found)}: reviews searched for {params['aspect_words']!r}"
    return make


def rating_variant():
    """Ablation: the same boost with the Airbnb rating of the aspect (1 to 5, mapped linearly to -1..1 as the
    signal; 0 without a rating) instead of the signal from the reviews. Only check-in and cleanliness have a rating;
    a query that asks for no aspect with a rating is ranked as setup 2."""
    aspects = load_aspects()
    weight = json.loads((ROOT / "configs" / "aspects.json").read_text(encoding="utf-8"))["boost_weight"]

    def make(config, query):
        found = [a for a in detect(query["query"], aspects) if a in RATINGS]
        if not found:
            return config, None
        params = config["query"]["params"]
        params["lexical_q"] = params["q"]
        ratings = [f"if(exists({RATINGS[a]}),div(sub(field({RATINGS[a]}),3),2),0)" for a in found]
        signal = ratings[0] if len(ratings) == 1 else f"div(sum({','.join(ratings)}),{len(ratings)})"
        params["aspect_boost"] = f"sum(1,product({weight:g},{signal}))"
        params["q"] = "{!boost b=$aspect_boost v=$lexical_q}"
        return config, f"{', '.join(found)}: {', '.join(RATINGS[a] for a in found)}"
    return make


def reviews15(config, query):
    """Ablation: weight 1.5 on the reviews instead of 0.5 (the best weight of the weights ablation, mostly from IN3),
    to see whether the signal adds more than giving the reviews more weight."""
    params = config["query"]["params"]
    assert 'v=$review_q}"^0.5' in params["q"]
    params["q"] = params["q"].replace('v=$review_q}"^0.5', 'v=$review_q}"^1.5')
    return config, None


def minilm(config, query):
    params = config["query"]["params"]
    params["q"] = params["q"].replace("f=vector ", "f=vector_minilm ").replace("$query_vector}", "$query_vector_minilm}")
    return config, None


def rerank(config, query):
    params = config["query"]["params"]
    params["rq"] = "{!rerank reRankQuery=$vq reRankDocs=%d reRankOperator=replace}" % DEPTH
    params["vq"] = "{!func}vectorSimilarity(FLOAT32,COSINE,vector,$query_vector)"
    return config, None


def minmax(config, query, solr):
    """The fused query, after one request per part for its highest and lowest score in the top DEPTH."""
    params = config["query"]["params"]
    params["lexical_q"], params["knn_q"] = params["q"], KNN
    terms = []
    for part, weight in [("lexical_q", ALPHA), ("knn_q", 1 - ALPHA)]:
        first = copy.deepcopy(config)
        first["query"]["params"]["q"] = params[part]
        docs = run(solr, first, {**query, "fields": "id,score", "limit": DEPTH})["docs"]
        if not docs:
            continue
        high, low = docs[0]["score"], docs[-1]["score"]
        scale = weight / max(high - low, 1e-9)
        terms.append(f"product({scale:.9g},max(0,sub(query(${part},0),{low:.9g})))")
    params["union"] = "{!bool should=$lexical_q should=$knn_q}"
    params["fused"] = "{!func}" + (f"sum({','.join(terms)})" if len(terms) > 1 else terms[0] if terms else "0")
    params["q"] = "{!bool filter=$union must=$fused}"
    return config, None


# name -> (setup, change of the config for one query or None)
VARIANTS = {
    "setup2": ("setup2", None),
    "dense": ("dense", None),
    "setup2_aspects": ("setup2", aspects_variant("")),
    "setup2_aspects_praise": ("setup2", aspects_variant("_praise")),
    "setup2_aspects_raw": ("setup2", aspects_variant("_raw")),
    "setup2_aspect_word": ("setup2", aspect_word_variant()),
    "setup2_rating": ("setup2", rating_variant()),
    "setup2_reviews15": ("setup2", reviews15),
    "dense_minilm": ("dense", minilm),
    "setup2_rerank": ("setup2", rerank),
    "setup2_minmax": ("setup2", "minmax"),
}


def read_queries(pattern, setup):
    files = sorted(ROOT.glob(pattern.format(setup=setup)))
    if not files:
        raise SystemExit(f"no query files match {pattern.format(setup=setup)}")
    return {p.name.split(".")[0].upper(): json.loads(p.read_text(encoding="utf-8")) for p in files}


def read_run(path):
    """query id -> {docid: score}. Compared by score and not by line order: Lucene breaks ties by the internal order
    of the documents, which a reindex changes, while trec_eval sorts by score and breaks ties itself."""
    if not path.exists():
        return None
    scores = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            qid, _, docid, _, score, _ = line.split()
            scores.setdefault(qid, {})[docid] = round(float(score), 4)
    return scores


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--queries", default="scripts/queries/in*.{setup}.json")
    ap.add_argument("--out", default="runs")
    ap.add_argument("--latency", default="evaluation/latency.csv")
    ap.add_argument("--only", nargs="+", choices=list(VARIANTS))
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    args = ap.parse_args()
    solr, out = args.solr.rstrip("/"), ROOT / args.out
    (out / "m3").mkdir(parents=True, exist_ok=True)
    configs = {s: load(s) for s in ("setup2", "dense")}
    for config in configs.values():  # load the models before timing
        for spec in config.get("embeddings", []):
            vector_params({"embeddings": [spec]}, {"q": f"${spec['param']}"}, "warm up")

    timings = []
    for name in args.only or VARIANTS:
        setup, change = VARIANTS[name]
        queries = read_queries(args.queries, setup)
        lines = []
        for qid, query in queries.items():
            config, note = copy.deepcopy(configs[setup]), None
            start = time.perf_counter()
            if change == "minmax":
                config, note = minmax(config, query, solr)
            elif change:
                config, note = change(config, query)
            docs = run(solr, config, {**query, "fields": "id,score"})["docs"]
            seconds = time.perf_counter() - start
            if change == "minmax":
                docs = [d for d in docs if d["score"] > 0]
            if change is rerank and len(docs) > DEPTH:
                # The top 100 come back with the cosine score ((1 + cos) / 2, under 1) and the rest with their BM25
                # score, which is larger; trec_eval sorts by score, so the score of rank 101 is added to the top 100
                # to keep the order of Solr in the run file
                docs = [{**d, "score": d["score"] + docs[DEPTH]["score"]} if i < DEPTH else d
                        for i, d in enumerate(docs)]
            timings.append({"system": name, "qid": qid, "seconds": round(seconds, 3)})
            lines += [f"{qid} Q0 {d['id']} {i} {d['score']:.6f} {name}" for i, d in enumerate(docs, 1)]
            if note is not None or name.startswith("setup2_aspects"):
                print(f"  {name} {qid}: {note or 'no aspect, same query as setup 2'}")
        path = out / (f"{name}.run" if name in MAIN else f"m3/{name}.run")
        if name in ("setup2", "dense"):  # reference runs: compared, not written over
            path = out / "m3" / f"{name}_check.run"
            reference = read_run(out / f"{name}.run")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        mean = statistics.mean(t["seconds"] for t in timings if t["system"] == name)
        print(f"{name}: wrote {path.relative_to(ROOT)}, mean {mean:.2f} s per query")
        if name in ("setup2", "dense") and reference:
            mine = read_run(path)
            same = all(mine[q] == reference.get(q) for q in mine)
            print(f"  same listings and scores as {args.out}/{name}.run: {same}")

    latency = ROOT / args.latency
    if args.only and latency.exists():  # keep the times of the systems that were not run again
        with open(latency, encoding="utf-8", newline="") as f:
            ran = {t["system"] for t in timings}
            timings = [r for r in csv.DictReader(f) if r["system"] not in ran] + timings
    with open(latency, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["system", "qid", "seconds"])
        w.writeheader()
        w.writerows(timings)
    print(f"wrote {args.latency}")


if __name__ == "__main__":
    main()
