"""P3 (p3_location): what the text of a query says about the place, as lists of listings.

Used by run_p3.py (the runs of the report) and by app/server.py (the final system of the page), so that both apply
the same condition. It needs data/processed/geo_features.csv (python scripts/p3/geo_features.py) and no Solr.

    from location import Location
    location = Location()                       # the table of distances and the dictionary parser
    plan = location.plan(query)                 # query: {"query": text, "filter": ["doc_type:listing", "city:lisboa"]}
    ids = final_ids(plan)                       # the listings that the text allows, as ids of the index, or None
    query = restricted(query, ids, drop_poi)    # the same query with a filter by id (no reindexing)

final_ids is p3_location, the variant "v1" of run_p3.py: the listings that are near every concept the text asks for
and are in the municipality of the text (widened to the neighbours that have the concept), or, if the text names only
a municipality, the listings of the municipality; None if the text says nothing about the place.
"""
import copy
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))  # geo_features and query_parser sit next to this file

import geo_features as gf  # noqa: E402
from query_parser import QueryParser  # noqa: E402


def solr_id(listing_id):
    return f"listing_{listing_id}"  # the id of a listing document in the index


def city_of(query):
    """The city area of the filters of a query file ("city:lisboa")."""
    for f in query.get("filter", []):
        m = re.fullmatch(r"city:(\w+)", f)
        if m:
            return m.group(1)
    return None


def make_plan(parser, geo, query):
    """What P3 gets out of one query: the concepts, the municipalities and the listings that satisfy them (as ids of
    the index; None where a condition does not apply)."""
    parsed = parser.parse(query["query"])
    city = city_of(query) or parsed.city
    municipality = parsed.municipality
    if municipality and parsed.city != city:  # a place of the other city area than the filter: not usable
        print(f"  warning: {municipality!r} is not in the city area {city!r} of the filter, ignored")
        municipality = None
    near = list(parsed.near)
    in_city = geo["city"] == city if city else np.ones(len(geo), dtype=bool)
    plan = {"near": near, "mentioned": list(parsed.mentioned), "city": city, "municipality": municipality,
            "municipalities": None, "ids_m": None, "ids_near": None, "ids_near_requested": None}
    if municipality:
        chosen = [municipality]
        for concept in near:
            for name in gf.expand(geo, city, municipality, concept)["municipality"]:
                if name not in chosen:
                    chosen.append(name)
        plan["municipalities"] = chosen
        plan["ids_m"] = [solr_id(i) for i in geo.loc[in_city & geo["municipality"].isin(chosen), "id"]]
    if near:
        def near_all(selection):
            for concept in near:
                selection = selection & (geo[f"dist_{concept}"] <= gf.RADIUS_M)
            return [solr_id(i) for i in geo.loc[selection, "id"]]
        chosen = plan["municipalities"]
        plan["ids_near"] = near_all(in_city & (geo["municipality"].isin(chosen) if chosen else True))
        if municipality and len(chosen) > 1:  # the fallback added municipalities
            plan["ids_near_requested"] = near_all(in_city & (geo["municipality"] == municipality))
    return plan


def final_ids(plan):
    """The listings of p3_location (the variant v1 of run_p3.py): near the concepts of the text, or in the
    municipality of the text if there is no concept; None if the text says nothing about the place."""
    return plan["ids_near"] if plan["near"] else plan["ids_m"]


def restricted(query, ids, drop_poi):
    """The query file with the listings limited to `ids` (a filter by id, so no reindex) and, with drop_poi, without
    its manual POI filters."""
    q = copy.deepcopy(query)
    q["filter"] = [f for f in q.get("filter", []) if not (drop_poi and f.startswith("{!parent"))]
    if ids is not None:
        q["filter"].append("{!terms f=id}" + (",".join(ids) if ids else "none"))
    return q


class Location:
    """The table of distances (geo_features.csv) and the parser that reads the place out of a query."""

    def __init__(self, geo=None):
        self.geo = gf.load() if geo is None else geo
        self.parser = QueryParser(self.geo)

    def plan(self, query):
        return make_plan(self.parser, self.geo, query)
