"""Search interface: a small Flask server between the browser and Solr, and one static page (app/static/).

It runs the same systems as the report: the setups with a config (setup1, setup2, dense), through run() of
scripts/solr_query.py, with the same query text and filters as scripts/queries/, and the M3 systems built on them as
in the runs:
  hybrid          RRF of setup 2 and dense (rrf of scripts/hybrid.py, the same k = 60 and depth 100)
  p4_aspects      P4: RRF of setup2_aspects (setup 2 with the aspect boost, aspects_variant of scripts/m3_runs.py)
                  and dense
  final           the final system (rerank of scripts/final_system.py): RRF of setup2_aspects and dense with depth
                  1000, the TinyBERT cross-encoder on the top 100 and, on a query that asks for an elevator, the
                  P1 rules over the whole list. Its ranking is kept for the last searches, so the map and the cards
                  of the same search do not run the cross-encoder twice. Needs sentence-transformers; without it
                  the system is left out of the page.
In the final system, P3 reads the location from the query text (scripts/p3/query_parser.py), as the runs of the
variant "filter" of scripts/p3/run_p3_systems.py: when the query asks for a concept near the listing ("near the
beach") and the "near" field of the form is empty, every retrieval part gets the municipality (with the fallback to
its neighbours of geo_features.expand) and the listings within 500 m of every concept asked as filters. The card then
shows the nearest POI of each concept (data/processed/pois_clean.csv). The other systems are the ones of the report
and do not use it; the baseline is compared without it.
The fused systems read the fields and the evidence of each listing from setup 2. setup2_aspects is only a part of
p4_aspects (an ablation run in the report), so it is not in the list of the page.
The browser does not talk to Solr directly (CORS).

When the query asks for an aspect (scripts/query_aspects.py), the page says which one and shows the aspect signal of
each listing, in every system whose index has it (setup 2 and the systems built on it). Each open listing also gets
its most similar listings in the same city, by the e5 vector of dense (a knn search from its own vector).

Solr has the distance of each POI but not its coordinates, so they are read from data/processed/pois_clean.csv.

Usage: python app/server.py [--port 5000] [--solr http://127.0.0.1:8983/solr]      (or make app)
"""
import argparse
import copy
import json
import math
import re
import sys
import time
import unicodedata
import urllib.error
from pathlib import Path

import numpy as np
import pandas as pd
from flask import Flask, abort, jsonify, request
from nltk.stem import PorterStemmer

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from final_system import rerank  # noqa: E402
from hybrid import rrf  # noqa: E402
from m3_runs import aspects_variant  # noqa: E402
from query_aspects import detect, load_aspects  # noqa: E402
from solr.solr_query import GENERIC, content_words, run, vector_params  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402
sys.path.insert(0, str(ROOT / "scripts" / "p3"))
import geo_features as gf  # noqa: E402
from run_p3_systems import Geo  # noqa: E402

SOLR = "http://127.0.0.1:8983/solr"
BASELINE = "setup2"  # the M2 system that the others are compared with
CARDS = 20           # results with a card and a price pin
DEPTH = 1000         # results on the map and depth of the comparison with the baseline, as in the TREC runs
REVIEWS = 20         # reviews added by each "Mostrar mais" of an open listing

SYSTEMS = {name: json.loads((ROOT / "configs" / f"{name}.json").read_text(encoding="utf-8"))
           for name in ("setup1", "setup2", "dense")}
RRF_K, RRF_DEPTH = 60, 100  # as scripts/hybrid.py (fixed before any run)
EVIDENCE = "setup2"         # the fused systems read the fields, reviews and POIs of each listing from here
SIMILAR = 5                 # similar listings shown for an open listing
XENC = "cross-encoder/ms-marco-TinyBERT-L2-v2"  # the cross-encoder of the final system (XENC of the Makefile)
FINAL_DEPTH, XENC_DEPTH, CHILDREN = 1000, 100, 10  # as runs/final.run (Makefile, scripts/final_system.py)
MODEL = None                # the cross-encoder, loaded at start
RANKINGS = {}               # the last rankings of the final system, by search


def derived(base, name, description, **extra):
    """An M3 system: the config of `base` (core, schema, child queries) with what makes it different."""
    return {**copy.deepcopy(SYSTEMS[base]), "setup": name, "description": description, **extra}


SYSTEMS["setup2_aspects"] = derived(
    "setup2", "setup2_aspects", "Setup 2 com os sinais por aspeto do P4: se a pesquisa pede um aspeto (sossego, "
    "família, check-in, vista, varanda, estacionamento, espaço, limpeza), o score sobe até 50% com o sinal das reviews.",
    aspects=True)
SYSTEMS["hybrid"] = derived(
    "setup2", "hybrid", "Híbrido: setup 2 (lexical) e dense (semântico) juntos por RRF (k = 60, top 100 de cada).",
    fusion=["setup2", "dense"])
SYSTEMS["p4_aspects"] = derived(
    "setup2", "p4_aspects", "P4: o híbrido com os sinais por aspeto, RRF do setup 2 + aspetos e do dense.",
    fusion=["setup2_aspects", "dense"])
SYSTEMS["final"] = derived(
    "setup2", "final", "Sistema final: setup 2 + aspetos e dense juntos por RRF (top 1000 de cada); um cross-encoder "
    "(TinyBERT) relê os primeiros 100 e, se a pesquisa pede elevador, as regras do P1 reordenam a lista pelo que a "
    "descrição e as reviews dizem do elevador. Se a pesquisa pede um local perto (\"near the beach\"), "
    "o P3 lê-o do texto e só ficam os alojamentos do município a menos de 500 m.",
    fusion=["setup2_aspects", "dense"], depth=FINAL_DEPTH, rerank=True, location=True)
HIDDEN = {"setup2_aspects"}  # a part of p4_aspects, not a setup of its own
LABELS = {"setup1": "setup 1 (M2)", "setup2": "setup 2 (M2)", "dense": "dense (semântico)",
          "hybrid": "hybrid (lexical + semântico)", "p4_aspects": "P4 aspetos (hybrid + aspetos)",
          "final": "final (hybrid + aspetos + cross-encoder + regras + localização)"}
ASPECTS = load_aspects()
ASPECT_BOOST = aspects_variant("")
ASPECT_NAMES = {"quiet": "sossego", "family": "família", "checkin": "check-in", "view": "vista",
                "terrace": "varanda ou terraço", "parking": "estacionamento", "spacious": "espaço",
                "clean": "limpeza"}

# "Near" filter: label, category and types of the POI. The first two are the filters of IN1 and IN2.
# The index only keeps the 5 nearest POIs of each category within 500 m, so a type can be hidden by others of its
# category. These types find at least 97% of the listings that really have one within 500 m; viewpoint (58%),
# bakery (79%), subway alone (80%), supermarket (81%), cafe (84%) and museum (91%) do not, so they are not offered.
NEAR = {
    "historic": ("monumento histórico", "tourism and heritage", "monument OR castle OR church OR memorial"),
    "beach": ("praia", "leisure", "beach OR beach_resort"),
    "rail": ("metro ou comboio", "transport", "subway OR station"),
    "park": ("parque", "leisure", "park"),
    "parking": ("estacionamento", "public parking", "parking"),
    "restaurant": ("restaurante", "food and drink", "restaurant"),
}
DISTANCES = [100, 200, 300, 500]  # 500 m is the radius of the index
GEO = None      # P3: the parser and the distances of every listing (scripts/p3), loaded at start
NEAREST = {}    # P3: (city, concept) -> (KD-tree of its POIs, their rows), for the POI shown on the card
CONCEPT_NAMES = {"beach": "praia", "park": "parque", "supermarket": "supermercado", "parking": "estacionamento",
                 "metro": "metro", "museum": "museu", "historic": "monumento histórico",
                 "food_drink": "restaurante ou bar"}
CITIES = {"porto": "Porto", "lisboa": "Lisboa"}

# The information needs of the report, as the form fields that give their setup 2 query
EXAMPLES = [
    {"label": "IN1", "q": "quiet apartment near historic monuments in Porto", "city": "porto", "near": "historic",
     "distance": 500},
    {"label": "IN2", "q": "family apartment close to the beach in Lisbon", "city": "lisboa", "guests": 4,
     "near": "beach", "distance": 500},
    {"label": "IN3", "q": "easy self check-in for a late arrival"},
    {"label": "IN4", "q": "apartment with a functioning elevator"},
]

CARD_FIELDS = ("id,name,city,neighbourhood_cleansed,price,accommodates,review_scores_rating,number_of_reviews,"
               "listing_url,picture_url,host_name,description,location,score")
WORD = re.compile(r"[^\W\d_]+")
STEMMER = PorterStemmer(mode=PorterStemmer.ORIGINAL_ALGORITHM)  # the one of the Solr analyzer

app = Flask(__name__)
app.json.ensure_ascii = False
app.json.sort_keys = False  # the order of NEAR and CITIES is the order of the form


# --- Query -----------------------------------------------------------------------------------------------------

def number(name, kind=float):
    """A numeric parameter of the request, or None if it is empty."""
    value = request.args.get(name, "").strip()
    if not value:
        return None
    try:
        if math.isfinite(result := kind(value)):
            return result
    except ValueError:
        pass
    abort(400, f"Valor inválido em {name}: {value}")


def location(text):
    """P3: what the query asks for near the listing, as the filters of the variant "filter" of
    scripts/p3/run_p3_systems.py, or None if it asks for no concept near the listing (the municipality alone does
    not restrict, as in the final system of the report)."""
    cond = GEO.conditions(text)
    parsed = cond["parsed"]
    if not parsed.near:
        return None
    filters = []
    if cond["munis"]:
        filters.append("neighbourhood_group_cleansed:(" + " OR ".join(f'"{m}"' for m in cond["munis"]) + ")")
    filters.append("{!terms f=id}" + ",".join(cond["near_ids"]) if cond["near_ids"] else "id:none")
    return {"concepts": list(parsed.near), "municipalities": cond["munis"] or [], "filters": filters}


def read_form():
    """The system, the query text, the filters of the request, the filter "near" and the location that P3 read
    from the text (final system only, when "near" is empty). Only known values and numbers reach the filters."""
    text = request.args.get("q", "").strip()
    if not text:
        abort(400, "Escreve uma pesquisa.")
    system = request.args.get("system") or BASELINE
    city, near = request.args.get("city", ""), request.args.get("near", "")
    if system not in SYSTEMS or (city and city not in CITIES) or (near and near not in NEAR):
        abort(400, "Sistema, cidade ou tipo de local desconhecido.")
    filters = ["doc_type:listing"]
    if city:
        filters.append(f"city:{city}")
    if guests := number("guests", int):
        filters.append(f"accommodates:[{guests} TO *]")
    low, high = number("price_min"), number("price_max")
    if low is not None or high is not None:
        filters.append(f"price:[{'*' if low is None else low} TO {'*' if high is None else high}]")
    if bbox := request.args.get("bbox"):
        try:
            south, west, north, east = (float(x) for x in bbox.split(","))
        except ValueError:  # not numbers, or not 4 of them
            abort(400, "Área do mapa inválida.")
        if not (-90 <= south <= north <= 90 and -180 <= west <= east <= 180):
            abort(400, "Área do mapa inválida.")
        filters.append(f"location:[{south},{west} TO {north},{east}]")
    near_q = None
    if near:
        distance = min(number("distance", int) or 500, 500)
        _, category, types = NEAR[near]
        near_q = f'doc_type:poi AND category:"{category}" AND distance_m:[0 TO {distance}] AND type:({types})'
    place = location(text) if SYSTEMS[system].get("location") and GEO and not near_q else None
    return system, text, filters, near_q, place


def with_place(filters, place):
    return [*filters, *place["filters"]] if place else filters


def boosts(system):
    """Whether a system uses the aspect signals (itself or in one of its parts)."""
    config = SYSTEMS[system]
    return bool(config.get("aspects")) or any(boosts(part) for part in config.get("fusion", []))


def has_signals(system):
    return SYSTEMS[system]["core"] == SYSTEMS[EVIDENCE]["core"]


def ranking(config, text, filters, near_q, params):
    """The fused ranking of a system, as [(id, score)]: RRF of the top `depth` of each part, as scripts/hybrid.py,
    and, for the final system, the re-ranking of scripts/final_system.py (the score is then 1 / rank)."""
    depth = config.get("depth", RRF_DEPTH)
    key = (config["setup"], text, tuple(filters), near_q, json.dumps(params, sort_keys=True))
    if key in RANKINGS:
        return RANKINGS[key]
    lists = [[d["id"] for d in search(part, text, filters, near_q, "id", depth, params=params)["docs"]]
             for part in config["fusion"]]
    fused = rrf(lists, RRF_K, depth)
    if config.get("rerank") and fused:
        query = {"query": text, "filter": filters, "params": params or {}}
        ids = rerank(SOLR, SYSTEMS[EVIDENCE]["core"], SYSTEMS[EVIDENCE], query, [d for d, _ in fused], MODEL,
                     xenc_depth=XENC_DEPTH, children=CHILDREN)
        fused = [(docid, 1 / rank) for rank, docid in enumerate(ids, 1)]
        if len(RANKINGS) >= 16:  # only the last searches
            RANKINGS.pop(next(iter(RANKINGS)))
        RANKINGS[key] = fused
    return fused


def fused_search(config, text, filters, near_q, fields, limit, children, params):
    """The ranking of a fused system; the page of results is then read from EVIDENCE (by id, in the fused order,
    with the fused score), which has the reviews and POIs of every listing."""
    fused = ranking(config, text, filters, near_q, params)
    page = fused[:limit]
    if not page:
        return {"numFound": 0, "docs": []}
    found = search(EVIDENCE, text, filters, near_q, fields, len(page), children,
                   params={**(params or {}), "q": "{!terms f=id v=$fused_ids}",
                           "fused_ids": ",".join(docid for docid, _ in page)})
    by_id = {d["id"]: d for d in found["docs"]}
    return {"numFound": len(fused), "docs": [{**by_id[docid], "score": score} for docid, score in page
                                             if docid in by_id]}


def search(system, text, filters, near_q, fields, limit, children=0, params=None):
    """Runs a query on a system and returns the Solr response ({"numFound", "docs"})."""
    config = SYSTEMS[system]
    if "fusion" in config:
        return fused_search(config, text, filters, near_q, fields, limit, children, params)
    if config.get("aspects"):  # the same query as the runs: q = {!boost b=1+w*signal v=<setup 2 q>}
        config, _ = ASPECT_BOOST(copy.deepcopy(config), {"query": text})
    params = dict(params or {})
    if config["nested"]["pois"]:
        if near_q:
            filters = [*filters, "{!parent which=$parents v=$near_q}"]
            params["near_q"] = near_q
        if children:
            if "poi_text" in config["query"]["params"]:
                # poi_text inherits the mm of the request when it counts for the score, but not inside a subquery;
                # without this, POIs that do not count for the score would be shown as evidence
                params["top_pois.mm"] = config["query"]["params"]["mm"]
            if near_q:  # the nearest POI that meets the filter
                fields += ",near_poi:[subquery]"
                params.update({"near_poi.q": near_q, "near_poi.fq": "{!term f=_nest_parent_ v=$row.id}",
                               "near_poi.sort": "distance_m asc", "near_poi.rows": 1,
                               "near_poi.fl": "id,poi_name,type,distance_m"})
    query = {"query": text, "filter": filters, "fields": fields, "limit": limit, "params": params}
    return run(SOLR, config, query, children)


def lookup(system, q, filters, fields, limit, text="", **params):
    """A query on the core of a system with its own q instead of the ranking of the system (the POIs or the reviews
    of a listing). The text, if any, is $user_q."""
    query = {"query": text, "filter": filters, "fields": fields, "limit": limit, "params": {"q": q, **params}}
    return run(SOLR, {"core": SYSTEMS[system]["core"], "query": {"params": {}}}, query)


# --- Evidence --------------------------------------------------------------------------------------------------

def fold(text):
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


def stem(word, stemmed):
    word = fold(word).lower()
    return STEMMER.stem(word) if stemmed else word


def snippet(text, wanted, stemmed, width=190):
    """About `width` characters of the text, where it has most words of the query, as [[text, is_match], ...]. Words
    match by their stem, like in the index (setup 1 does not stem, so there only the same word matches)."""
    text = re.sub(r"<[^>]+>|\s+", " ", text).strip()
    hits = [(m.start(), m.end(), s) for m in WORD.finditer(text) if (s := stem(m[0], stemmed)) in wanted]
    start, end = 0, len(text)
    if len(text) > width:
        if hits:  # 30 characters before the hit followed by most different words of the query
            best = max(hits, key=lambda h: len({s for a, _, s in hits if h[0] <= a < h[0] + width - 30}))
            start = min(max(best[0] - 30, 0), len(text) - width)
            if start:
                start = text.find(" ", start) + 1  # from the start of a word
        if len(text) - start > width:
            cut = text.rfind(" ", start + width // 2, start + width)  # up to the end of a word
            end = cut if cut > 0 else start + width
    parts, pos = [["… ", False]] if start else [], start
    for a, b, _ in hits:
        if start <= a and b <= end:
            parts += [[text[pos:a], False], [text[a:b], True]]
            pos = b
    parts.append([text[pos:end] + (" …" if end < len(text) else ""), False])
    return [p for p in parts if p[0]]


def hide_host(text, doc):
    """Replaces the name of the host in a text by [host]: the demo video is archived. The words that are also in the
    title, the area or GENERIC ("Porto Apartments") are kept, and so are names of other people."""
    known = {w.lower() for w in WORD.findall(f"{doc.get('name', '')} {doc.get('neighbourhood_cleansed', '')}")}
    names = {w for w in WORD.findall(doc.get("host_name", ""))
             if len(w) > 2 and w.lower() not in known and w.lower() not in GENERIC and w.lower() not in ("and", "the")}
    forms = {f for w in names for f in (w, w.capitalize(), w.upper(), fold(w), fold(w).capitalize())
             if f[0].isupper()}  # "Grace" is a name, "grace" is a word
    return re.sub(r"\b(?:" + "|".join(map(re.escape, forms)) + r")\b", "[host]", text) if forms else text


def photo(url):
    """The 320 px version of a listing photo (about 10 KB; the original can have more than 1 MB)."""
    if not url:
        return None
    return re.sub(r"(muscache\.com)/pictures/", r"\1/im/pictures/", url.split("?")[0]) + "?im_w=320"


def poi(doc, listing_id):
    """A POI of a listing with its coordinates. The id of the nested document is <listing id>_<osm id>."""
    lat, lon = POIS.get(doc["id"].removeprefix(f"{listing_id}_"), (None, None))
    return {"name": doc["poi_name"], "type": doc.get("type"), "category": doc.get("category"),
            "distance": round(doc["distance_m"]), "lat": lat, "lon": lon}


def query_words(system, text):
    """The content words of the query as the system indexes them (stems, except in setup 1), and whether it stems."""
    stemmed = SYSTEMS[system]["schema"]["text"]["description"] != "text_simple"
    return {stem(w, stemmed) for w in WORD.findall(content_words(text))}, stemmed


def review(r, doc, wanted, stemmed):
    """A review of the listing doc. The score is the one of the system's review query, the same that ranks them."""
    return {"date": r.get("date", "")[:7], "translated": r.get("lang") != "en", "score": round(r.get("score", 0), 2),
            "text": snippet(hide_host(r.get("comments_en", ""), doc), wanted, stemmed)}


def card_fields(system, text):
    """The fields of a card: with the signal of each aspect that the query asks for, if the index has them."""
    found = detect(text, ASPECTS) if has_signals(system) else []
    return CARD_FIELDS + "".join(f",{ASPECTS[a]['field']}" for a in found)


def nearest(doc, place):
    """P3: the nearest POI of each concept that the query asks for near the listing, with its distance."""
    if not place:
        return []
    lat, lon = map(float, doc["location"].split(","))
    out = []
    for concept in place["concepts"]:
        tree, rows = NEAREST.get((doc.get("city"), concept), (None, None))
        if tree is None:
            continue
        distance, i = tree.query(gf.dp.to_xyz(np.array([lat]), np.array([lon])))
        row = rows.iloc[int(np.ravel(i)[0])]
        out.append({"name": row["name"] if isinstance(row["name"], str) else CONCEPT_NAMES[concept],
                    "type": row["type"], "category": row["category"], "concept": CONCEPT_NAMES[concept],
                    "distance": round(float(np.ravel(distance)[0])), "lat": row["latitude"], "lon": row["longitude"]})
    return out


def card(doc, rank, system, text, place=None):
    wanted, stemmed = query_words(system, text)
    lat, lon = map(float, doc["location"].split(","))
    reviews = doc.get("top_reviews", {"numFound": 0, "docs": []})
    near, matching = (doc.get(k, {}).get("docs") for k in ("near_poi", "top_pois"))
    evidence = (near or matching or [None])[0]
    return {
        "id": doc["id"], "rank": rank, "lat": lat, "lon": lon, "name": doc.get("name", ""),
        "url": doc.get("listing_url"), "photo": photo(doc.get("picture_url")), "city": CITIES.get(doc.get("city")),
        "area": doc.get("neighbourhood_cleansed"), "price": doc.get("price"), "guests": doc.get("accommodates"),
        "rating": doc.get("review_scores_rating"), "review_count": doc.get("number_of_reviews"),
        "description": snippet(hide_host(doc.get("description", ""), doc), wanted, stemmed),
        "matching_reviews": reviews["numFound"],
        "reviews": [review(r, doc, wanted, stemmed) for r in reviews["docs"]],
        "poi": poi(evidence, doc["id"]) if evidence else None,
        "location": nearest(doc, place),
        "signals": [{"aspect": ASPECT_NAMES.get(a, a), "value": round(doc[ASPECTS[a]["field"]], 2)}
                    for a in detect(text, ASPECTS) if ASPECTS[a]["field"] in doc],
    }


# --- Routes ----------------------------------------------------------------------------------------------------

@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/options")
def options():
    return jsonify(
        systems=[{"id": s, "label": LABELS.get(s, s), "description": c["description"], "pois": c["nested"]["pois"]}
                 for s, c in SYSTEMS.items() if s not in HIDDEN],
        baseline=BASELINE, cards=CARDS, depth=DEPTH, cities=CITIES, distances=DISTANCES, examples=EXAMPLES,
        near={k: v[0] for k, v in NEAR.items()})


@app.get("/api/search")
def api_search():
    """The cards: the first results with the reviews and the POI that best match the query."""
    system, text, filters, near_q, place = read_form()
    start = time.perf_counter()
    response = search(system, text, with_place(filters, place), near_q, card_fields(system, text), CARDS, children=3)
    seconds = time.perf_counter() - start
    return jsonify(found=response["numFound"], seconds=round(seconds, 2),
                   location=place and {"concepts": [CONCEPT_NAMES[c] for c in place["concepts"]],
                                       "municipalities": place["municipalities"], "radius": gf.RADIUS_M},
                   near_ignored=bool(near_q) and not SYSTEMS[system]["nested"]["pois"],
                   aspects=[ASPECT_NAMES.get(a, a) for a in detect(text, ASPECTS)], boosts=boosts(system),
                   results=[card(d, i, system, text, place) for i, d in enumerate(response["docs"], 1)])


@app.get("/api/points")
def api_points():
    """What the page asks for after the cards, as it is slower: the remaining results for the map, as
    [id, lat, lon, price, rank], and the rank of each card in the baseline (null if it is not in its top DEPTH)."""
    system, text, filters, near_q, place = read_form()
    docs = search(system, text, with_place(filters, place), near_q, "id,location,price,score", DEPTH)["docs"]
    ranks = None
    if system != BASELINE:
        baseline = search(BASELINE, text, filters, near_q, "id,score", DEPTH)["docs"]
        position = {d["id"]: i for i, d in enumerate(baseline, 1)}
        ranks = {d["id"]: position.get(d["id"]) for d in docs[:CARDS]}
    return jsonify(baseline_ranks=ranks,
                   points=[[d["id"], *map(float, d["location"].split(",")), d.get("price"), i]
                           for i, d in enumerate(docs, 1) if i > CARDS])


@app.get("/api/listing/<listing_id>")
def api_listing(listing_id):
    """One result of a search (same parameters) with all its POIs, nearest first."""
    system, text, filters, near_q, place = read_form()
    response = search(system, text, [*with_place(filters, place), "{!term f=id v=$listing_id}"], near_q,
                      card_fields(system, text), 1,
                      children=3, params={"listing_id": listing_id})
    if not response["docs"]:
        abort(404, "Alojamento não encontrado nesta pesquisa.")
    pois = lookup(BASELINE, "doc_type:poi", ["{!term f=_nest_parent_ v=$listing_id}"],
                  "id,poi_name,category,type,distance_m", 1000, sort="distance_m asc", listing_id=listing_id)
    return jsonify(listing=card(response["docs"][0], number("rank", int), system, text, place),
                   pois=[poi(d, listing_id) for d in pois["docs"]])


@app.get("/api/listing/<listing_id>/reviews")
def api_reviews(listing_id):
    """The next REVIEWS reviews of a listing that match the query, from position `start` (0 is the best). They come
    in the order of the cards (the score of the system's review query), so the page asks for start=3 after the 3 of
    the card."""
    system, text, _, _, _ = read_form()
    review_q = SYSTEMS[system]["query"]["params"].get("review_q")
    if not review_q:
        abort(404, "Este sistema não tem as reviews dos alojamentos.")
    found = lookup(system, "{!term f=id v=$listing_id}", [], "name,neighbourhood_cleansed,host_name", 1,
                   listing_id=listing_id)["docs"]
    if not found:
        abort(404, "Alojamento não encontrado.")
    reviews = lookup(system, review_q, ["{!term f=_nest_parent_ v=$listing_id}", "doc_type:review"],
                     "id,date,lang,comments_en,score", REVIEWS, text=text, start=max(number("start", int) or 0, 0),
                     listing_id=listing_id)
    wanted, stemmed = query_words(system, text)
    return jsonify(found=reviews["numFound"], reviews=[review(r, found[0], wanted, stemmed) for r in reviews["docs"]])


@app.get("/api/listing/<listing_id>/similar")
def api_similar(listing_id):
    """The SIMILAR listings of the same city nearest to this one by the e5 vector of dense (name, amenities and
    description): a knn search from the listing's own vector, the same for every system and query. The similarity
    is the cosine (Lucene's score is (1 + cos) / 2)."""
    found = lookup("dense", "{!term f=id v=$listing_id}", [], "id,city,vector", 1, listing_id=listing_id)["docs"]
    if not found or not found[0].get("vector"):
        abort(404, "Este alojamento não tem vetor no dense (corre make index).")
    doc = found[0]
    knn = "{!knn f=vector topK=%d}%s" % (SIMILAR + 1, json.dumps(doc["vector"]))
    hits = lookup("dense", knn, ["doc_type:listing", f"city:{doc['city']}"],
                  "id,name,neighbourhood_cleansed,price,listing_url,score", SIMILAR + 1)["docs"]
    return jsonify(similar=[{"id": h["id"], "name": h.get("name", ""), "area": h.get("neighbourhood_cleansed"),
                             "price": h.get("price"), "url": h.get("listing_url"),
                             "similarity": round(2 * h["score"] - 1, 2)}
                            for h in hits if h["id"] != listing_id][:SIMILAR])


@app.errorhandler(400)
@app.errorhandler(404)
def bad_request(error):
    return jsonify(error=error.description), error.code


@app.errorhandler(urllib.error.HTTPError)
def solr_error(error):
    app.logger.error("Solr %s: %s", error.code, error.read().decode(errors="replace")[:1500])
    return jsonify(error="O Solr recusou a pesquisa (detalhes no terminal do servidor)."), 502


@app.errorhandler(urllib.error.URLError)
@app.errorhandler(ConnectionError)
def solr_down(error):
    return jsonify(error="O Solr não responde. Liga-o com: make solr-up"), 502


def load_location():
    """P3: the parser, the distances of every listing and a KD-tree of the POIs of each concept per city."""
    global GEO
    GEO = Geo()
    pois = pd.read_csv(ROOT / "data" / "processed" / "pois_clean.csv",
                       usecols=["city", "name", "category", "type", "latitude", "longitude"])
    for city in pois["city"].unique():
        for concept, types in gf.CONCEPTS.items():
            rows = pois[(pois["city"] == city) & pois["type"].isin(types)].reset_index(drop=True)
            if len(rows):
                NEAREST[(city, concept)] = (cKDTree(gf.dp.to_xyz(rows["latitude"].to_numpy(),
                                                                 rows["longitude"].to_numpy())), rows)


def load_pois():
    path = ROOT / "data" / "processed" / "pois_clean.csv"
    if not path.exists():
        raise SystemExit(f"{path} not found: run make process first")
    df = pd.read_csv(path, usecols=["osm_id", "latitude", "longitude"])
    return dict(zip(df["osm_id"], zip(df["latitude"], df["longitude"])))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--solr", default=SOLR)
    args = ap.parse_args()
    SOLR = args.solr.rstrip("/")
    POIS = load_pois()
    load_location()
    content_words("warm up")  # loads scikit-learn now and not in the first search
    try:
        from scripts.p1.p1_experiment import load_cross_encoder
        MODEL = load_cross_encoder(XENC)
    except SystemExit as error:  # sentence-transformers is not installed
        print(f"{error}\nThe final system is left out of the page.", flush=True)
        del SYSTEMS["final"]
    for config in SYSTEMS.values():  # and the embedding models that the systems use (about 10 s)
        vector_params(config, config["query"]["params"], "warm up")
    print(f"Search interface at http://127.0.0.1:{args.port}", flush=True)
    app.run(port=args.port, threaded=True)
