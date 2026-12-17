"""Defines the explicit Solr schema of a setup (configs/<setup>.json) and indexes data/processed/documents.jsonl.

Setup 1 indexes the listings alone; setup 2 sends each listing as a parent document with its reviews and pois
as nested child documents (see configs/ and docs/report_solr_schema.md). The dense setup has the listings with their pois
(for the "near" filters) and dense vectors per listing.

Two optional blocks of a setup add fields to each listing:
  "embeddings"  one dense vector field per entry, from the file of scripts/get_embeddings.py (dense; setup 2 also
                has the e5 vector, for the native hybrid variants of M3)
  "signals"     every column of a CSV (keyed by listing id) whose name starts with the given prefix, as pfloat
                fields; setup 2 has the aspect signals of P4 (data/processed/aspects.csv, scripts/aspect_signals.py),
                for the boost of the lexical part. Neither block changes the ranking of the setup's own query.

The schema that is applied is also written to configs/schema_<setup>.json, in the Schema API format
(add-field-type, add-field), so the repository always has the exact schema of each core.

Usage: python scripts/solr/solr_index.py --setup configs/setup2.json [--solr http://127.0.0.1:8983/solr]
                                         [--batch 200] [--limit N] [--reset] [--schema-only]
"""
import argparse
import csv
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # data_processing.py sits at the repo root
import data_processing as dp  # noqa: E402
from scripts.data.translate_reviews import load_translations  # noqa: E402
from scripts.p1.elevator_scoring import score_listing  # noqa: E402
from scripts.solr.solr_analysis import define_analysis, field_types  # noqa: E402
from scripts import translate_wikipedia  # noqa: E402

DOCS = "data/processed/documents.jsonl"

# Redundant or without value for search. Dropped before indexing, and removed from the schema if left over.
# latitude and longitude are kept in the documents only to build `location`.
DROP = ["price_quote_raw", "price_quote_total_price", "price_quote_price_per_night",
        "price_quote_checkin_date", "price_quote_checkout_date", "latitude", "longitude",
        "minimum_minimum_nights", "maximum_minimum_nights", "minimum_maximum_nights",
        "maximum_maximum_nights", "maximum_nights", "minimum_nights_avg_ntm", "maximum_nights_avg_ntm",
        "hosts_time_as_user_years", "hosts_time_as_user_months", "hosts_time_as_host_years",
        "hosts_time_as_host_months", "host_profile_id", "host_profile_url", "host_picture_url",
        "host_has_profile_pic", "host_id", "host_url", "calculated_host_listings_count",
        "calculated_host_listings_count_entire_homes", "calculated_host_listings_count_private_rooms",
        "calculated_host_listings_count_shared_rooms", "scrape_id", "last_scraped", "calendar_last_scraped",
        "source", "license", "estimated_occupancy_l365d", "estimated_revenue_l365d", "reviewer_id",
        "osm_id", "wikipedia_url"]


def call(url, payload):
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    for attempt in range(5):
        try:
            return urllib.request.urlopen(req, timeout=600).read()
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{e}\n{e.read().decode()[:2000]}")
        except (ConnectionError, urllib.error.URLError):
            # A dropped connection (Docker network, Solr busy): the same batch is sent again, and documents with the
            # same id replace the ones already sent, so nothing is duplicated
            if attempt == 4:
                raise
            time.sleep(30)


def schema_fields(schema, vector_fields=(), signal_fields=()):
    """The (name, type, extra attributes) of every field of a setup, from its "schema" block, plus its vector
    and signal fields."""
    display = set(schema["display_only"])
    not_stored = set(schema["not_stored"])

    def field(name, type_, **kw):
        # Display-only fields are returned in results, never searched, filtered or sorted
        extra = {"indexed": False, "docValues": False} if name in display else {}
        return {"name": name, "type": type_, "stored": name not in not_stored, **extra, **kw}
    fields = [field(n, t) for n, t in schema["text"].items()]
    fields += [field(r["field"], r["type"]) for r in schema["review_text"].values()]
    fields += [field(n, "string") for n in schema["string"]]
    fields += [field(n, "string", multiValued=True) for n in schema["multi_string"]]
    fields += [field(n, "pint") for n in schema["int"]]
    fields += [field(n, "plong") for n in schema["long"]]
    fields += [field(n, "pfloat") for n in schema["float"]]
    fields += [field(n, "pdate") for n in schema["date"]]
    fields.append(field(schema["location"], "location"))
    fields += [field(name, schema["vector"]["type"], indexed=True) for name in vector_fields]
    fields += [field(name, "pfloat") for name in signal_fields]
    return fields


def vector_type(spec):
    """The dense vector field type of a setup, as in tutorial 7: HNSW graph, cosine similarity."""
    return {"name": spec["type"], "class": "solr.DenseVectorField", "vectorDimension": spec["dimension"],
            "similarityFunction": spec["similarity"], "knnAlgorithm": "hnsw"}


def load_vectors(config):
    """vector field -> {listing id -> vector (a list)}, from the files written by get_embeddings.py."""
    vectors = {}
    for spec in config.get("embeddings", []):
        path = ROOT / spec["file"]
        if not path.exists():
            raise SystemExit(f"{path} not found: run python scripts/get_embeddings.py --setup <setup> first")
        data = np.load(path)
        vectors[spec["field"]] = dict(zip(data["ids"].tolist(), data["vectors"].tolist()))
    return vectors


def load_signals(config):
    """listing id -> {signal field: value}, from the "signals" block (empty without one)."""
    if "signals" not in config:
        return {}
    spec = config["signals"]
    with open(ROOT / spec["file"], encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    names = [c for c in rows[0] if c.startswith(spec["prefix"])]
    return {f"listing_{r['id']}": {n: float(r[n]) for n in names} for r in rows}


def signal_names(config):
    """The signal fields of a setup, from the header of its signals file."""
    if "signals" not in config:
        return []
    with open(ROOT / config["signals"]["file"], encoding="utf-8", newline="") as f:
        return [c for c in next(csv.reader(f)) if c.startswith(config["signals"]["prefix"])]


# _nest_parent_ holds the id of the parent listing of each review and POI; Solr fills it when the field exists
NEST_PARENT = {"name": "_nest_parent_", "type": "string", "indexed": True, "stored": True}


def schema_json(solr, config):
    """The schema of a setup in the Schema API format: its text field types and every field it declares.
    The other field types (string, pint, pfloat, plong, pdate, location) come with Solr's _default configset."""
    types = field_types(solr, config["analysis"])
    if "vector" in config["schema"]:
        types.append(vector_type(config["schema"]["vector"]))
    vector_fields = [spec["field"] for spec in config.get("embeddings", [])]
    fields = schema_fields(config["schema"], vector_fields, signal_names(config))
    return {"add-field-type": types, "add-field": fields + [NEST_PARENT]}


def schema_path(config):
    return ROOT / "configs" / f"schema_{config['setup']}.json"


def define_schema(solr, config):
    # The _default configset guesses the type of unknown fields (schemaless); here every field is declared
    call(f"{solr}/config", {"set-user-property": {"update.autoCreateFields": "false"}})
    schema = schema_json(solr, config)
    schema_path(config).write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    define_analysis(solr, config["analysis"], config["synonyms"], schema["add-field-type"])
    for name in DROP:
        if exists(solr, name):
            call(f"{solr}/schema", {"delete-field": {"name": name}})
    # Fields may already exist when the script is rerun, so replace instead of add
    for f in schema["add-field"]:
        r = json.loads(call(f"{solr}/schema", {"add-field": f}) if not exists(solr, f["name"])
                       else call(f"{solr}/schema", {"replace-field": f}))
        assert "errors" not in r, r


def exists(solr, name):
    try:
        urllib.request.urlopen(f"{solr}/schema/fields/{name}")
        return True
    except urllib.error.HTTPError:
        return False


class PoiDensity:
    """Counts the OSM POIs within dp.POI_RADIUS_M of a listing. The nested pois are capped per category
    by the pipeline, so they cannot be counted to tell a busy area from a rural one."""

    def __init__(self):
        pois = dp.load_pois()
        self.all = cKDTree(dp.to_xyz(pois["latitude"].to_numpy(), pois["longitude"].to_numpy()))
        food = pois[pois["category"] == "food and drink"]
        self.food = cKDTree(dp.to_xyz(food["latitude"].to_numpy(), food["longitude"].to_numpy()))

    def add(self, doc):
        point = dp.to_xyz(np.array([doc["latitude"]]), np.array([doc["longitude"]]))
        doc["poi_count_500m"] = int(self.all.query_ball_point(point, dp.POI_RADIUS_M, return_length=True)[0])
        doc["food_count_500m"] = int(self.food.query_ball_point(point, dp.POI_RADIUS_M, return_length=True)[0])


def clean(doc, date_fields):
    if doc.get("latitude") is not None and doc.get("longitude") is not None:
        doc["location"] = f"{doc['latitude']},{doc['longitude']}"
    for k in DROP:
        doc.pop(k, None)
    for k in date_fields:
        if doc.get(k):
            doc[k] = doc[k][:10] + "T00:00:00Z"
    return doc


def report(solr, start):
    """Prints what the core actually holds per doc_type, the indexing time and the index size."""
    def get(url):
        return json.loads(urllib.request.urlopen(url, timeout=600).read())

    root, core = solr.rstrip("/").rsplit("/", 1)
    facets = get(f"{solr}/select?q=*:*&rows=0&facet=true&facet.field=doc_type")["facet_counts"]["facet_fields"]
    counts = facets["doc_type"]
    print("documents:", dict(zip(counts[::2], counts[1::2])))
    index = get(f"{root}/admin/cores?action=STATUS&core={core}")["status"][core]["index"]
    print(f"indexing time: {time.time() - start:.0f} s, index size: {index['size']}")


def nest(doc, config, translations, wiki_en=None):
    """Keeps (setups 2 and 3) or removes (setup 1) the child documents.

    Only English reviews are kept: those in English, and the translations of the languages in
    `review_translated`, all in comments_en. A review in one of those languages without a translation yet is
    skipped, and so is a review in any other language. With `wiki_en` (url -> English text, p2_synonyms), each POI
    with a Wikipedia article also gets its translation in wikipedia_text_en."""
    schema, dates = config["schema"], config["schema"]["date"]
    reviews, pois = doc.pop("reviews", []), doc.pop("pois", [])
    if config["nested"]["reviews"]:
        kept = []
        for r in reviews:
            comments, lang = r.pop("comments"), r.get("lang")
            if lang in schema["review_translated"]:
                comments = translations.get(r["id"])
            elif lang != "en":
                comments = None
            if comments:
                r["comments_en"] = comments
                kept.append(clean(r, dates))
        doc["reviews"] = kept
    if config["nested"]["pois"]:
        for p in pois:  # own field, so the POI names do not distort the statistics of the listing `name`
            p["poi_name"] = p.pop("name")
            if wiki_en and wiki_en.get(p.get("wikipedia_url")):
                p["wikipedia_text_en"] = wiki_en[p["wikipedia_url"]]
        doc["pois"] = [clean(p, dates) for p in pois]
    if config["setup"] == "setup2":
        # Review dicts carry their ISO date, so score_listing applies recency precedence.
        doc.update(score_listing(
            doc.get("description", ""),
            doc.get("reviews", []),
            doc.get("amenities", []),
        ))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--setup", default="configs/setup2.json", help="configs/<setup>.json")
    ap.add_argument("--solr", default="http://127.0.0.1:8983/solr", help="Solr base URL; the core is in the setup")
    ap.add_argument("--batch", type=int, default=200)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--reset", action="store_true", help="delete every document before indexing")
    ap.add_argument("--schema-only", action="store_true",
                    help="only define the schema (and write configs/schema_<setup>.json), without indexing")
    args = ap.parse_args()

    config = json.loads(Path(args.setup).read_text(encoding="utf-8"))
    solr = f"{args.solr.rstrip('/')}/{config['core']}"
    define_schema(solr, config)
    print(f"schema written to configs/{schema_path(config).name}")
    if args.schema_only:
        return
    density = PoiDensity()
    translations = load_translations() if config["nested"]["reviews"] else {}
    print(f"{len(translations)} translated reviews")
    vectors, signals = load_vectors(config), load_signals(config)
    for name, by_id in vectors.items():
        print(f"{len(by_id)} listing vectors in {name}")
    if signals:
        print(f"{len(next(iter(signals.values())))} signals of {len(signals)} listings")
    wiki_en = None
    if config.get("wikipedia_en"):
        wiki_en = translate_wikipedia.load_translations()
        print(f"{len(wiki_en)} Wikipedia articles translated to English")
        if not wiki_en:
            raise SystemExit("no data/processed/wikipedia_en.jsonl: run make translate-wikipedia first")
    if args.reset:
        call(f"{solr}/update?commit=true", {"delete": {"query": "*:*"}})
    start = time.time()
    batch, total = [], 0
    with open(DOCS, encoding="utf-8") as f:
        for line in f:
            listing = json.loads(line)
            density.add(listing)  # needs latitude and longitude, which clean() drops
            nest(listing, config, translations, wiki_en)
            for name, by_id in vectors.items():
                listing[name] = by_id[listing["id"]]
            listing.update(signals.get(listing["id"], {}))
            batch.append(clean(listing, config["schema"]["date"]))
            if len(batch) == args.batch:
                call(f"{solr}/update", batch)
                total += len(batch)
                batch = []
                print(f"{chr(13)}indexed {total}", end="", flush=True)
            if args.limit and total + len(batch) >= args.limit:
                break
    if batch:
        call(f"{solr}/update", batch)
        total += len(batch)
    call(f"{solr}/update", {"commit": {}})
    print(f"{chr(13)}indexed {total} listings into {config['core']}, committed")
    report(solr, start)


if __name__ == "__main__":
    main()
