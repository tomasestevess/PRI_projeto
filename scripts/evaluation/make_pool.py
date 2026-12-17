"""Builds the evaluation pool of each information need, to be judged by hand.

The pool of a need has:
  1. the top k (default 50) of each run, merged without duplicates. The runs are the ones of make runs
     and, with --extra-runs, other runs to be compared on the same judgements, such as the tie variants of
     scripts/evaluation/tie_ablation.py (runs/tie/*.run); --extra-k pools a shorter top of those (e.g. 10 for ablations);
  2. a semi-automatic extension: the results ranked k+1 to --tfidf-depth (default 200) in the main runs are
     scored by tf-idf against the topic (title and description in docs/topics/topics.trec), over the name and
     description of each listing, and the --tfidf-n (default 10) best of each need are added, so that relevant
     listings just below the top k are also judged. The rest of those results are not judged.

For each pooled listing, the display fields and the reviews and POIs that best match the topic's query are fetched
from the setup with nested documents (setup 2), through Solr's [subquery] transformer (child_params in
solr_query.py), so the raters see the evidence of each listing next to it. The query of each topic is read from its
query file, scripts/queries/<qid>.<setup>.json.

Usage: python scripts/evaluation/make_pool.py [--k 50] [--children 3] [--extra-runs "runs/tie/*.run"] [--extra-k 10]
                                   [--tfidf-depth 200] [--tfidf-n 10] [--exclude evaluation/pool.csv]
With --exclude, the listings of earlier pools are left out, so the new pool has only what is still to judge (as for
the runs of P2, make pool-p2).
Writes evaluation/pool.csv, with one row per (qid, docid), one relevance column per rater, the final decision and
notes. Rows are sorted by docid, and the CSV does not say which run returned each listing, at which rank or
whether it came from the tf-idf step, so raters are not biased; that is in evaluation/pool_sources.csv (the sources
file is named after the pool: --out evaluation/pool_m3.csv writes evaluation/pool_m3_sources.csv).

Incremental pool, for new runs judged on top of the earlier judgements: --exclude leaves out the listings that are
already in the given pools, so only the new ones are written, e.g.
    python scripts/evaluation/make_pool.py --setup configs/setup2.json --runs runs/dense.run runs/hybrid.run runs/p4_aspects.run \
        --extra-runs "runs/m3/*.run" --extra-k 10 --tfidf-n 0 --exclude evaluation/pool.csv evaluation/p2/pool.csv \
        --out evaluation/pool_m3.csv
"""
import argparse
import csv
import glob
import json
import re
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.solr.solr_query import child_params, content_words, query_path, with_synonyms, word_pattern  # noqa: E402

RATERS = ["rel_A", "rel_B", "rel_C", "rel_D"]
FIELDS = ("id,name,neighbourhood_cleansed,price,accommodates,number_of_reviews,listing_url,description,amenities,"
          "property_type,bedrooms,beds,review_scores_checkin")
REVIEW_CHARS = 600  # longer reviews are cut in the CSV
CANDIDATES = 5  # children fetched per child shown, as only those with a word of the query are kept


def read_run(path):
    ranks = defaultdict(dict)
    # qid -> docid -> rank
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        qid, _, docid, rank, _, _ = line.split()
        ranks[qid][docid] = int(rank)
    return ranks


def read_topics(path):
    """qid -> title and description of docs/topics/topics.trec."""
    text = Path(path).read_text(encoding="utf-8")
    topics = {}
    for top in re.findall(r"<top>(.*?)</top>", text, re.S):
        qid = re.search(r"<num>\s*Number:\s*(\S+)", top).group(1)
        title = re.search(r"<title>(.*)", top).group(1).strip()
        desc = re.search(r"<desc>\s*Description:(.*)", top).group(1).strip()
        topics[qid] = f"{title} {desc}"
    return topics


def solr_select(solr, config, params):
    body = urllib.parse.urlencode({**params, "wt": "json"}, doseq=True).encode()
    req = urllib.request.Request(f"{solr}/{config['core']}/select", body,
                                 {"Content-Type": "application/x-www-form-urlencoded"})
    return json.loads(urllib.request.urlopen(req, timeout=300).read())["response"]["docs"]


def fetch_metadata(solr, config, docids, query=None, children=0):
    """Display fields of the given listings, from the core of `config`. With a query and children > 0, also the
    `children` reviews and POIs of each listing with words of the query, best match first ([subquery] with the
    looser EVIDENCE queries of solr_query.py: the setup's own child queries can hide the evidence a rater needs)."""
    params = {"q": "{!terms f=id}" + ",".join(docids), "fq": "doc_type:listing", "fl": FIELDS, "rows": len(docids)}
    if query and children:
        sub, fl = child_params(config, query, children * CANDIDATES, evidence=True)
        params.update(sub)
        cond = poi_condition(query)
        if cond:  # the POIs that meet the need's own condition (e.g. a beach within 500 m), nearest first
            params.update({"near_pois.q": cond, "near_pois.fq": "{!term f=_nest_parent_ v=$row.id}",
                           "near_pois.fl": "poi_name,type,distance_m", "near_pois.sort": "distance_m asc",
                           "near_pois.rows": children})
            fl.append("near_pois:[subquery]")
        params["fl"] = ",".join([FIELDS, *fl])
    return {d["id"]: d for d in solr_select(solr, config, params)}


def poi_condition(query):
    """The POI query of a block join filter of the query file ({!parent ... v='<POI query>'}), or None."""
    for f in query.get("filter", []):
        m = re.match(r"\{!parent\b[^}]*\bv='(.*)'\}$", f)
        if m:
            return m.group(1)
    return None


def condition_cell(d):
    """The POIs of a listing that meet the need's POI condition, as text ("" if the need has none)."""
    near = d.get("near_pois")
    if near is None:
        return ""
    return "\n".join(f"{p.get('poi_name', '')} ({p.get('type', '')}, {p.get('distance_m', 0):.0f} m)"
                     for p in near.get("docs", [])) or "none"


def build_pool(runs, k):
    """qid -> docid -> set of the runs that have it in their top k."""
    pool = defaultdict(lambda: defaultdict(set))
    for name, run in runs.items():
        for qid, docs in run.items():
            for docid, rank in docs.items():
                if rank <= k:
                    pool[qid][docid].add(name)
    return pool


def tfidf_candidates(solr, config, runs, pool, topics, k, depth, n):
    """The n listings of each need, ranked k+1..depth in the main runs and not pooled yet, that are most similar
    to the topic by tf-idf over their name and description: qid -> [(docid, score)]."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.metrics.pairwise import linear_kernel

    chosen = {}
    for qid in sorted(pool):
        cands = sorted({d for run in runs.values() for d, r in run.get(qid, {}).items()
                        if k < r <= depth and d not in pool[qid]})
        if not cands or qid not in topics:
            chosen[qid] = []
            continue
        docs = solr_select(solr, config, {"q": "{!terms f=id}" + ",".join(cands), "fq": "doc_type:listing",
                                          "fl": "id,name,description", "rows": len(cands)})
        texts = {d["id"]: f"{d.get('name', '')} {d.get('description', '')}" for d in docs}
        ids = [c for c in cands if c in texts]
        vec = TfidfVectorizer(stop_words="english", sublinear_tf=True)
        matrix = vec.fit_transform([texts[c] for c in ids] + [topics[qid]])
        scores = linear_kernel(matrix[-1], matrix[:-1]).ravel()  # cosine: the rows are L2-normalised
        ranked = sorted(zip(ids, scores), key=lambda x: -x[1])
        chosen[qid] = [(d, float(s)) for d, s in ranked[:n] if s > 0]
        print(f"{qid}: {len(cands)} results ranked {k + 1}-{depth} not in the pool; tf-idf adds {len(chosen[qid])}")
    return chosen


def children_cells(d, words, n):
    """Number of matching reviews and POIs of a listing, and the n best ones as text, for the CSV. Only reviews
    that contain a word of the query are kept: Solr's stemming also matches other words with the same stem
    ("functioning" and "functional"), which are no evidence."""
    pattern = word_pattern(words)
    keep = (lambda text: bool(pattern.search(text))) if pattern else (lambda text: True)
    reviews, pois = d.get("top_reviews", {}), d.get("top_pois", {})
    review_text = "\n\n".join([f"[{r.get('date', '')[:10]}] {r.get('comments_en', '')[:REVIEW_CHARS]}"
                               for r in reviews.get("docs", []) if keep(r.get("comments_en", ""))][:n])
    # POIs are not filtered: many match through the (Portuguese) text of their Wikipedia article, not their name
    poi_text = "\n".join([f"{p.get('poi_name', '')} ({p.get('type', '')}, {p.get('distance_m', 0):.0f} m)"
                          for p in pois.get("docs", [])][:n])
    return [reviews.get("numFound", ""), review_text, pois.get("numFound", ""), poi_text]


def text_cells(d, words):
    """The sentences of the description and the amenities of a listing that have words of the query."""
    pattern = word_pattern(words)
    if not pattern:
        return ["", ""]
    sentences = re.split(r"(?<=[.!?])\s+", d.get("description", ""))
    return [" [...] ".join(s for s in sentences if pattern.search(s)),
            "; ".join(a for a in d.get("amenities", []) if pattern.search(a))]


def write_pool(path, pool, meta, words, n, kept_rows=None):
    """Writes the pool; the rows of kept_rows ((qid, docid) -> row of an earlier pool) are copied as they were, so
    the evidence of a listing that may already be judged does not change when the pool is rebuilt."""
    kept_rows = kept_rows or {}
    header = ["qid", "docid", "name", "neighbourhood_cleansed", "price", "accommodates", "property_type", "bedrooms",
              "beds", "review_scores_checkin", "number_of_reviews",
              "listing_url", "description_matches", "amenities_matches",
              "matching_reviews", "top_reviews", "matching_pois", "top_pois", "condition_pois", *RATERS, "final", "notes"]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for qid in sorted(pool):
            for docid in sorted(pool[qid]):
                if (qid, docid) in kept_rows:
                    w.writerow([kept_rows[(qid, docid)].get(c, "") for c in header])
                    continue
                d = meta.get(qid, {}).get(docid, {})
                w.writerow([qid, docid, d.get("name", ""), d.get("neighbourhood_cleansed", ""),
                            d.get("price", ""), d.get("accommodates", ""), d.get("property_type", ""),
                            d.get("bedrooms", ""), d.get("beds", ""), d.get("review_scores_checkin", ""),
                            d.get("number_of_reviews", ""),
                            d.get("listing_url", ""), *text_cells(d, words.get(qid, [])),
                            *children_cells(d, words.get(qid, []), n), condition_cell(d), *[""] * (len(RATERS) + 2)])


def write_sources(path, pool, tfidf, kept_scores=None):
    scores = {**(kept_scores or {}), **{(q, d): s for q, picks in tfidf.items() for d, s in picks}}
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["qid", "docid", "sources", "tfidf_score"])
        for qid in sorted(pool):
            for docid in sorted(pool[qid]):
                s = scores.get((qid, docid))
                if isinstance(s, float):
                    s = f"{s:.4f}"
                w.writerow([qid, docid, ";".join(sorted(pool[qid][docid])), s or ""])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=50, help="pool depth: top k of each run (default 50)")
    ap.add_argument("--children", type=int, default=3,
                    help="reviews and POIs shown per listing, the ones that best match the query (0: none)")
    ap.add_argument("--setup", nargs="+", default=["configs/setup1.json", "configs/setup2.json"])
    ap.add_argument("--runs", nargs="+", default=["runs/setup1.run", "runs/setup2.run"])
    ap.add_argument("--extra-runs", nargs="*", default=[],
                    help="more runs (or glob patterns, e.g. \"runs/tie/*.run\") whose top k is also pooled")
    ap.add_argument("--extra-k", type=int, help="pool depth of the extra runs (default: --k)")
    ap.add_argument("--tfidf-depth", type=int, default=200, help="last rank of the main runs scored by tf-idf")
    ap.add_argument("--tfidf-n", type=int, default=10, help="listings added per need by tf-idf (0: none)")
    ap.add_argument("--topics", default="docs/topics/topics.trec")
    ap.add_argument("--queries", default="scripts/queries", help="folder of the query files <qid>.<setup>.json")
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    ap.add_argument("--out", default="evaluation/pool.csv")
    ap.add_argument("--keep", nargs="*", default=[],
                    help="earlier pool or pool_sources CSVs whose listings stay in the pool (e.g. after a setup change, "
                         "so the earlier runs can still be evaluated on the same judgements). The rows of a pool CSV "
                         "are copied unchanged, and its sources (<pool>_sources.csv) are kept and extended with the "
                         "runs that also return the listing now")
    ap.add_argument("--query-setup", help="read the query files <qid>.<this>.json (default: the setup that gives the "
                                          "evidence); p2_synonyms uses the query files of setup 2")
    ap.add_argument("--exclude", nargs="*", default=[],
                    help="earlier pool CSVs whose listings are left out of this pool (already judged there)")
    args = ap.parse_args()
    solr = args.solr.rstrip("/")

    configs = [json.loads(Path(p).read_text(encoding="utf-8")) for p in args.setup]
    main_runs = {Path(p).stem: read_run(p) for p in args.runs}
    extra = sorted({p for pattern in args.extra_runs for p in (glob.glob(pattern) or [pattern])})
    extra_runs = {Path(p).stem: read_run(p) for p in extra}
    runs = {**main_runs, **extra_runs}
    pool = build_pool(main_runs, args.k)
    for qid, docs in build_pool(extra_runs, args.extra_k or args.k).items():
        for docid, names in docs.items():
            pool[qid][docid] |= names

    # Fields and children come from the setup with nested reviews and POIs; the listing fields are the same in
    # every core, so a setup without children only loses the evidence columns
    source = next((c for c in configs if c["nested"]["reviews"] or c["nested"]["pois"]), configs[0])
    tfidf = {}
    if args.tfidf_n:
        tfidf = tfidf_candidates(solr, source, main_runs, pool, read_topics(args.topics), args.k,
                                 args.tfidf_depth, args.tfidf_n)
        for qid, picks in tfidf.items():
            for docid, _ in picks:
                pool[qid][docid].add("tfidf")
    kept, kept_rows, kept_scores = 0, {}, {}
    for path in args.keep:
        with open(path, encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        sources_path = Path(path).with_name(f"{Path(path).stem}_sources.csv")
        earlier = {}
        if rows and "sources" in rows[0]:
            earlier = {(r["qid"], r["docid"]): r for r in rows}
        elif sources_path.exists():
            with open(sources_path, encoding="utf-8", newline="") as f:
                earlier = {(r["qid"], r["docid"]): r for r in csv.DictReader(f)}
        for r in rows:
            key = (r["qid"], r["docid"])
            if r["docid"] not in pool[r["qid"]]:
                kept += 1
            if "name" in r:
                kept_rows[key] = r
            names = set(filter(None, earlier.get(key, {}).get("sources", "").split(";")))
            pool[r["qid"]][r["docid"]] |= names or {"earlier pool"}
            if earlier.get(key, {}).get("tfidf_score"):
                kept_scores[key] = earlier[key]["tfidf_score"]
    if args.keep:
        print(f"{kept} listings kept from the earlier pool ({', '.join(args.keep)})")
    excluded = 0
    for path in args.exclude:
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                if pool.get(r["qid"], {}).pop(r["docid"], None) is not None:
                    excluded += 1
    if args.exclude:
        print(f"{excluded} listings left out, already in {', '.join(args.exclude)}")
    top_k = {qid: sum(1 for s in docs.values() if s & runs.keys()) for qid, docs in pool.items()}

    meta, words = {}, {}
    for qid, docs in pool.items():
        query_file = query_path(args.queries, qid, args.query_setup or source["setup"])
        query = json.loads(query_file.read_text(encoding="utf-8")) if query_file.exists() else None
        words[qid] = with_synonyms(content_words(query["query"]).split(), source["synonyms"]) if query else []
        if query is None and args.children:
            print(f"{qid}: no {query_file}, so no reviews or POIs are shown")
        try:
            new = sorted(d for d in docs if (qid, d) not in kept_rows)  # kept rows are copied, not fetched again
            meta[qid] = fetch_metadata(solr, source, new, query, args.children) if new else {}
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{source['setup']}: {e}\n{e.read().decode()[:1500]}")

    tops = f"the top {args.k} of {len(main_runs)} runs"
    if extra_runs:
        tops += f" and the top {args.extra_k or args.k} of {len(extra_runs)}"
    for qid in sorted(pool):
        print(f"{qid}: {len(pool[qid])} listings to judge ({top_k[qid]} from {tops}, "
              f"{len(pool[qid]) - top_k[qid]} from tf-idf or the earlier pool)")
    write_pool(args.out, pool, meta, words, args.children, kept_rows)
    sources = str(Path(args.out).with_name(f"{Path(args.out).stem}_sources.csv"))
    write_sources(sources, pool, tfidf, kept_scores)
    print(f"wrote {args.out} and {sources}")


if __name__ == "__main__":
    main()
