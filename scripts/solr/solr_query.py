"""Runs a query file (scripts/queries/*.json) against one or more setups and prints the results.

The query file is the same for every setup: the text, the filters and the fields to return. How the text is
matched (analyzers, qf/pf, nested documents) comes from the "query" block of the setup config.

With --children N, each listing also returns its N reviews and N POIs that best match the query, ranked by
score, through Solr's [subquery] transformer. The child queries are the ones of the setup config ("review_q" and
"poi_text"), so the children shown are the ones that contributed to the score of the listing. Setups without
nested documents (setup 1) are not affected.

A query file is a JSON object with "query" (the text), "filter" (a list of fq), "fields" (fl) and "limit" (rows).
For each entry of a setup's "embeddings" list whose parameter ($query_vector) the query refers to, the text is
turned into a vector (scripts/get_embeddings.py, with the model's query prefix) and sent with the request, by POST
as in tutorial 7. A setup whose query does not use the vectors (setup 2) never computes them. The filters are applied
before the knn search, so topK counts only the listings that pass them.

Usage: python scripts/solr/solr_query.py <query.json> --setup configs/setup1.json configs/setup2.json
       python scripts/solr/solr_query.py <query.json> --setup configs/setup2.json --children 3
       add --trec runs/setup1.run to also write a TREC run file
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Pseudo-field returned for each listing -> (doc_type of the children, key of their query in the setup config,
# fields shown)
CHILDREN = {"top_reviews": ("review", "review_q", "id,date,lang,comments_en,score"),
            "top_pois": ("poi", "poi_text", "id,poi_name,category,type,distance_m,wikipedia_title,score")}


# Looser child queries to show the evidence of a listing to a rater (evidence=True): any content word of the query
# (mm=1, stop words removed first, as POI names are analysed without stop words), best match first
EVIDENCE = {"review_q": "{!edismax qf='comments_en' mm=1 v=$uq}",
            "poi_text": "{!edismax qf='poi_name^2 wikipedia_title^2 wikipedia_text' mm=1 v=$uq}"}


# Words that almost every listing or review has, so they are no evidence for a need
GENERIC = {"apartment", "apartments", "flat", "place", "stay", "porto", "lisbon", "lisboa"}


def content_words(text):
    """The words of a query that are evidence: without English stop words and GENERIC words
    ("apartment with a functioning elevator" -> "functioning elevator")."""
    from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS
    return " ".join(w for w in re.findall(r"[^\W\d_]+", text)
                    if w.lower() not in ENGLISH_STOP_WORDS and w.lower() not in GENERIC)


def with_synonyms(words, langs):
    """The words plus their synonyms in the setup's synonym lists (SYNONYMS in solr_analysis.py), so that the evidence
    shown to a rater also has the reviews that match through a synonym ("elevator" -> also "lift")."""
    from scripts.solr.solr_analysis import SYNONYMS
    out = list(words)
    for lang in langs:
        for group in SYNONYMS[lang]:
            if any(w.lower() in group for w in words):
                out += [t for t in group if " " not in t and t not in out]
    return out


def query_path(folder, qid, setup):
    """The query file of a need for a setup, <qid>.<setup>.json; p2_synonyms has none and uses the one of setup 2."""
    path = Path(folder) / f"{qid.lower()}.{setup}.json"
    return path if path.exists() else Path(folder) / f"{qid.lower()}.setup2.json"


def word_pattern(words):
    """A regex for the given words matched by their first letters, so "check" also finds "checked" and "arrival"
    finds "arriving" (None without words)."""
    stems = [w.lower()[:min(len(w), max(4, len(w) - 2))] for w in words if len(w) > 2]
    return re.compile(r"\b(?:" + "|".join(map(re.escape, stems)) + r")\w*", re.I) if stems else None


def child_params(config, query, n, evidence=False):
    """The [subquery] parameters that return the n best matching children of each listing, and their fl entries.
    By default the child queries are the setup's, so the children shown are the ones that count in the score; with
    evidence=True they are the looser EVIDENCE queries. Subquery parameters lose their prefix inside the subquery and
    do not see the top-level ones, so the query text is passed again as `<name>.uq` and the child query refers to it
    as $uq instead of $user_q."""
    setup_params = config["query"]["params"]
    params, fl = {}, []
    for name, (doc_type, key, fields) in CHILDREN.items():
        if key not in setup_params:  # setup without nested documents of this kind
            continue
        child_q = EVIDENCE[key] if evidence else setup_params[key].replace("$user_q", "$uq")
        text = content_words(query["query"]) if evidence else query["query"]
        params.update({f"{name}.q": child_q, f"{name}.uq": text,
                       f"{name}.fq": ["{!term f=_nest_parent_ v=$row.id}", f"doc_type:{doc_type}"],
                       f"{name}.fl": fields, f"{name}.rows": n})
        fl.append(f"{name}:[subquery]")
    return params, fl


def vector_params(config, params, text):
    """The vector of the query text for each vector parameter that the parameters refer to ($query_vector)."""
    used = " ".join(v for v in params.values() if isinstance(v, str))
    specs = [s for s in config.get("embeddings", []) if f"${s['param']}" in used]
    if not specs:
        return {}
    from scripts.get_embeddings import query_vector  # loads torch, only for the setups that need it
    return {s["param"]: query_vector(text, s) for s in specs}


def run(solr, config, query, children=0):
    params = {**config["query"]["params"], **query.get("params", {}), "user_q": query["query"],
              "fq": query.get("filter", []), "fl": query["fields"], "rows": query.get("limit", 10),
              "wt": "json"}
    params.setdefault("q", query["query"])  # setup 1: edismax on the text itself
    params.update(vector_params(config, params, query["query"]))
    if children:
        sub, fl = child_params(config, query, children)
        params.update(sub)
        if fl:
            params["fl"] = ",".join([params["fl"], *fl])
    body = urllib.parse.urlencode(params, doseq=True).encode()
    req = urllib.request.Request(f"{solr}/{config['core']}/select", body,
                                 {"Content-Type": "application/x-www-form-urlencoded"})
    for attempt in range(3):  # Solr can reset the connection while it warms up or reloads
        try:
            return json.loads(urllib.request.urlopen(req, timeout=300).read())["response"]
        except (ConnectionError, urllib.error.URLError):
            if attempt == 2:
                raise
            time.sleep(5)


def print_children(doc):
    for name in CHILDREN:
        if name not in doc:
            continue
        sub = doc[name]
        print(f"           {name}: {sub['numFound']} matching")
        for c in sub["docs"]:
            if name == "top_reviews":
                print(f"             {c.get('score', 0):6.2f}  {c.get('date', '')[:10]}  "
                      f"{c.get('comments_en', '')[:110]!r}")
            else:
                print(f"             {c.get('score', 0):6.2f}  {c.get('poi_name', '')!r} "
                      f"({c.get('type', '')}, {c.get('distance_m', 0):.0f} m)")


def main():
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles use cp1252 and fail on names with other characters
    ap = argparse.ArgumentParser()
    ap.add_argument("query", help="query file")
    ap.add_argument("--setup", nargs="+", required=True)
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr")
    ap.add_argument("--raw", action="store_true", help="print the JSON response")
    ap.add_argument("--children", type=int, default=0, metavar="N",
                    help="also return the N reviews and N POIs of each listing that best match the query")
    ap.add_argument("--trec", help="append the results to this TREC run file (qid Q0 docid rank score runid)")
    args = ap.parse_args()
    query = json.loads(Path(args.query).read_text(encoding="utf-8"))
    for path in args.setup:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
        try:
            response = run(args.solr.rstrip("/"), config, query, args.children)
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{config['setup']}: {e}\n{e.read().decode()[:1500]}")
        if args.trec:  # qid comes from the file name: in3.setup1.json -> IN3
            qid = Path(args.query).name.split(".")[0].upper()
            with open(args.trec, "a", encoding="utf-8") as f:
                for rank, d in enumerate(response["docs"], 1):
                    f.write(f"{qid} Q0 {d['id']} {rank} {d.get('score', 0):.6f} {config['setup']}\n")
        print(f"\n== {config['setup']}: {response['numFound']} results for {query['query']!r}")
        # With --trec the whole list (up to 1000) goes to the run file; the screen only shows the top 10
        for d in response["docs"][:10] if args.trec else response["docs"]:
            if args.raw:
                print(json.dumps(d, ensure_ascii=False))
                continue
            print(f"{d.get('score', 0):7.2f}  {d.get('id')}  {d.get('name', '')[:50]!r}  "
                  f"{d.get('neighbourhood_cleansed', '')}  {d.get('price', '')}")
            print_children(d)


if __name__ == "__main__":
    main()