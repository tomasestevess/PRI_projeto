"""P3 unit tests: the query parser, the fallback by municipality, the filters and the boost of run_p3.py.

They need neither Solr nor data/processed/geo_features.csv: the table of listings is built here, with the
coordinates of the municipalities of the proposal's own example ("praia em Lisboa" -> Oeiras and Cascais).

Usage: python scripts/p3/test_p3.py      (make p3-test)
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT, Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import geo_features as gf  # noqa: E402
import query_parser as qp  # noqa: E402
import location  # noqa: E402
import run_p3  # noqa: E402

FAR = 5000.0  # a distance that is not near, to any concept

# city, municipality (as written in the index), latitude, longitude, listings, listings with a beach within 500 m,
# listings (the first ones of the municipality) that also have a museum within 500 m
PLACES = [
    ("lisboa", "Lisboa", 38.72, -9.14, 100, 0, 0),
    ("lisboa", "Amadora", 38.75, -9.23, 100, 0, 0),      # 8 km from Lisboa, no beach: must be skipped
    ("lisboa", "Sintra", 38.80, -9.38, 50, 0, 0),
    ("lisboa", "Oeiras", 38.69, -9.31, 100, 30, 0),      # 15 km
    ("lisboa", "Cascais", 38.70, -9.42, 300, 250, 100),  # 24 km
    ("lisboa", "Lourinh", 39.24, -9.31, 1, 0, 0),        # the data drops the accented letter
    ("lisboa", "Sobral De Monte Agrao", 38.99, -9.15, 1, 0, 0),
    ("porto", "PORTO", 41.15, -8.61, 100, 40, 0),
    ("porto", "VILA NOVA DE GAIA", 41.13, -8.61, 100, 20, 0),
    ("porto", "PÓVOA DE VARZIM", 41.38, -8.76, 100, 100, 0),
]


def make_geo():
    """A table like geo_features.csv, with the columns that P3 reads."""
    rows, next_id = [], 1000
    for city, name, lat, lon, listings, beach, museum in PLACES:
        for k in range(listings):
            row = {"id": next_id, "city": city, "municipality": name, "municipality_key": gf.norm(name),
                   "latitude": lat, "longitude": lon}
            row.update({f"dist_{c}": FAR for c in gf.CONCEPTS})
            row.update({f"zone_{c}_m": FAR for c in gf.CONCEPTS})
            if k < beach:
                row["dist_beach"] = 100.0
            if k < museum:
                row["dist_museum"] = 100.0
            rows.append(row)
            next_id += 1
    return pd.DataFrame(rows)


class ParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geo = make_geo()
        cls.parser = qp.QueryParser(cls.geo)

    def parse(self, text):
        got = self.parser.parse(text)
        return got.near, got.mentioned, got.city, got.municipality

    def test_the_examples_and_the_needs_of_the_m2(self):
        with contextlib.redirect_stdout(io.StringIO()):
            failed = qp.check(self.parser)
        self.assertEqual(failed, 0)

    def test_a_concept_is_a_condition_only_after_a_cue(self):
        self.assertEqual(self.parse("apartment with parking in Porto")[:2], ([], ["parking"]))
        self.assertEqual(self.parse("apartment near the beach")[:2], (["beach"], []))
        self.assertEqual(self.parse("apartamento perto da praia")[:2], (["beach"], []))

    def test_the_cue_reaches_at_most_three_other_words(self):
        self.assertEqual(self.parse("near a big old beach")[0], ["beach"])              # a, big, old
        self.assertEqual(self.parse("near a very big old beach")[:2], ([], ["beach"]))  # four other words
        self.assertEqual(self.parse("close to a big old beach")[0], [])                 # "to" is one of them too

    def test_a_stop_word_ends_the_reach_of_the_cue(self):
        near, mentioned, _, _ = self.parse("near the centre with a park")
        self.assertEqual((near, mentioned), ([], ["park"]))

    def test_the_cue_stays_open_across_concepts(self):
        self.assertEqual(self.parse("near a park and a supermarket in Porto")[0], ["park", "supermarket"])

    def test_the_longest_phrase_wins(self):
        self.assertEqual(self.parse("near the car park")[0], ["parking"])
        self.assertEqual(self.parse("perto do parque de estacionamento")[0], ["parking"])

    def test_accents_case_and_spacing_do_not_matter(self):
        self.assertEqual(self.parse("quiet flat in the PÓVOA   de varzim")[2:], ("porto", "PÓVOA DE VARZIM"))

    def test_names_that_the_index_writes_differently(self):
        self.assertEqual(self.parse("junto à praia na Lourinhã")[2:], ("lisboa", "Lourinh"))
        self.assertEqual(self.parse("a flat in Sobral de Monte Agraço")[3], "Sobral De Monte Agrao")
        self.assertEqual(self.parse("flat in Lisbon")[3], "Lisboa")
        self.assertEqual(self.parse("flat in Oporto")[3], "PORTO")
        self.assertEqual(self.parse("flat in Gaia")[3], "VILA NOVA DE GAIA")

    def test_only_the_first_place_counts(self):
        self.assertEqual(self.parse("near the beach in Cascais, a train to Lisbon")[3], "Cascais")

    def test_a_place_inside_the_reach_of_a_cue_still_counts_as_a_word(self):
        self.assertEqual(self.parse("apartment near the Porto metro station"), (["metro"], [], "porto", "PORTO"))

    def test_nothing_in_the_query_means_no_condition(self):
        self.assertEqual(self.parse("apartment with a river view"), ([], [], None, None))

    def test_the_five_queries_of_p3_mean_what_the_criteria_say(self):
        expected = {  # near, city, municipality
            "l01": (["beach"], "lisboa", "Lisboa"),
            "l02": (["beach"], "lisboa", "Cascais"),
            "l03": (["museum"], "lisboa", "Lisboa"),
            "l04": (["historic"], "lisboa", "Sintra"),
            "l05": (["park", "supermarket"], "porto", "PORTO"),
        }
        for qid, want in expected.items():
            for setup in ("setup2", "dense"):
                text = json.loads((ROOT / f"scripts/queries/p3/{qid}.{setup}.json").read_text("utf-8"))["query"]
                got = self.parser.parse(text)
                self.assertEqual((got.near, got.city, got.municipality), want, f"{qid} {setup}: {text!r}")


class FallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geo = make_geo()

    def names(self, city, municipality, concept, **kwargs):
        return list(gf.expand(self.geo, city, municipality, concept, **kwargs)["municipality"])

    def test_a_municipality_with_the_concept_is_alone(self):
        self.assertEqual(self.names("porto", "PORTO", "beach"), ["PORTO"])
        self.assertEqual(self.names("lisboa", "Cascais", "beach"), ["Cascais"])

    def test_praia_em_lisboa_includes_oeiras_and_cascais(self):
        self.assertEqual(self.names("lisboa", "Lisboa", "beach"), ["Lisboa", "Oeiras", "Cascais"])

    def test_a_municipality_without_the_concept_is_skipped_however_near_it_is(self):
        table = gf.expand(self.geo, "lisboa", "Lisboa", "beach")
        self.assertNotIn("Amadora", set(table["municipality"]))  # 8 km away, but nothing to add
        self.assertNotIn("Sintra", set(table["municipality"]))
        self.assertEqual(list(table["role"]), ["requested", "added", "added"])
        self.assertTrue((table["km"].iloc[1:] > 0).all())

    def test_it_stops_when_there_are_enough_candidates(self):
        self.assertEqual(self.names("lisboa", "Lisboa", "beach", min_candidates=20), ["Lisboa", "Oeiras"])

    def test_it_never_goes_farther_than_the_limit(self):
        self.assertEqual(self.names("lisboa", "Lisboa", "beach", max_km=20), ["Lisboa", "Oeiras"])

    def test_the_municipality_with_a_share_below_the_minimum_is_not_enough(self):
        # 1 listing in 100 is exactly the minimum of 1%: it is enough, so the query is not widened
        geo = self.geo.copy()
        lisboa = geo.index[geo["municipality"] == "Lisboa"]
        geo.loc[lisboa[0], "dist_beach"] = 100.0
        self.assertEqual(list(gf.expand(geo, "lisboa", "Lisboa", "beach")["municipality"]), ["Lisboa"])
        geo.loc[lisboa[0], "dist_beach"] = FAR
        self.assertGreater(len(gf.expand(geo, "lisboa", "Lisboa", "beach")), 1)

    def test_the_other_city_area_is_never_searched(self):
        self.assertFalse(set(self.names("lisboa", "Lisboa", "beach")) & {"PORTO", "VILA NOVA DE GAIA"})

    def test_an_unknown_municipality_is_an_error(self):
        with self.assertRaises(ValueError):
            gf.expand(self.geo, "lisboa", "Atlantis", "beach")
        with self.assertRaises(ValueError):  # Porto is not a municipality of the area of Lisboa
            gf.expand(self.geo, "lisboa", "PORTO", "beach")

    def test_an_unknown_concept_is_an_error(self):
        with self.assertRaises(ValueError):
            gf.municipalities(self.geo, "volcano")


class PlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geo = make_geo()
        cls.parser = qp.QueryParser(cls.geo)

    def plan(self, text, *filters):
        query = {"query": text, "filter": ["doc_type:listing", *filters]}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            plan = run_p3.make_plan(self.parser, self.geo, query)
        return plan, out.getvalue()

    def ids_of(self, *names):
        return {run_p3.solr_id(i) for i in self.geo.loc[self.geo["municipality"].isin(names), "id"]}

    def test_the_fallback_widens_the_municipalities_and_the_near_listings(self):
        plan, _ = self.plan("quiet apartment close to the beach in Lisbon", "city:lisboa")
        self.assertEqual(plan["near"], ["beach"])
        self.assertEqual(plan["municipalities"], ["Lisboa", "Oeiras", "Cascais"])
        self.assertEqual(set(plan["ids_m"]), self.ids_of("Lisboa", "Oeiras", "Cascais"))
        self.assertEqual(len(plan["ids_near"]), 30 + 250)
        self.assertEqual(plan["ids_near_requested"], [])  # without the fallback, Lisboa has no listing near a beach

    def test_without_a_widening_there_is_no_second_list(self):
        plan, _ = self.plan("apartment close to the beach in Porto", "city:porto")
        self.assertEqual(plan["municipalities"], ["PORTO"])
        self.assertEqual(len(plan["ids_near"]), 40)
        self.assertIsNone(plan["ids_near_requested"])

    def test_two_concepts_must_both_be_near(self):
        plan, _ = self.plan("apartment near the beach and a museum in Cascais", "city:lisboa")
        self.assertEqual(plan["near"], ["beach", "museum"])
        self.assertEqual(len(plan["ids_near"]), 100)

    def test_a_place_without_a_condition_limits_only_the_municipality(self):
        plan, _ = self.plan("quiet apartment in Cascais", "city:lisboa")
        self.assertEqual(plan["near"], [])
        self.assertEqual(set(plan["ids_m"]), self.ids_of("Cascais"))
        self.assertIsNone(plan["ids_near"])

    def test_a_condition_without_a_place_limits_the_city_area(self):
        plan, _ = self.plan("apartment near the beach", "city:lisboa")
        self.assertIsNone(plan["municipalities"])
        self.assertIsNone(plan["ids_m"])
        self.assertEqual(len(plan["ids_near"]), 30 + 250)  # Lisboa area only, not the 160 of the Porto area

    def test_a_place_of_the_other_city_area_than_the_filter_is_ignored(self):
        plan, out = self.plan("apartment near the beach in Porto", "city:lisboa")
        self.assertIsNone(plan["municipality"])
        self.assertIn("warning", out)

    def test_a_query_with_nothing_to_extract_is_left_alone(self):
        plan, _ = self.plan("apartment with a river view", "city:porto")
        self.assertEqual((plan["near"], plan["municipality"], plan["ids_m"], plan["ids_near"]), ([], None, None, None))


class FinalIdsTests(unittest.TestCase):
    """final_ids is p3_location, the variant v1 of run_p3.py and the filter of the final system on the page."""

    @classmethod
    def setUpClass(cls):
        cls.geo = make_geo()
        cls.loc = location.Location(cls.geo)

    def ids(self, text, *filters):
        query = {"query": text, "filter": ["doc_type:listing", *filters]}
        with contextlib.redirect_stdout(io.StringIO()):
            return location.final_ids(self.loc.plan(query))

    def test_a_concept_limits_to_the_listings_that_are_near_it(self):
        ids = self.ids("quiet apartment close to the beach in Lisbon", "city:lisboa")
        self.assertEqual(len(ids), 30 + 250)
        self.assertTrue(all(i.startswith("listing_") for i in ids))

    def test_a_municipality_alone_limits_to_the_municipality(self):
        self.assertEqual(len(self.ids("quiet apartment in Cascais", "city:lisboa")), 300)

    def test_a_text_that_says_nothing_about_the_place_does_not_limit(self):
        self.assertIsNone(self.ids("apartment with a river view", "city:porto"))
        self.assertIsNone(self.ids("apartment with free parking", "city:porto"))  # only mentioned, not near

    def test_a_concept_nobody_has_gives_no_listing_and_the_filter_matches_nothing(self):
        ids = self.ids("apartment near the museum in Porto", "city:porto")
        self.assertEqual(ids, [])
        self.assertEqual(location.restricted({"query": "q", "filter": []}, ids, False)["filter"], ["{!terms f=id}none"])

    def test_the_variant_v1_of_the_runs_uses_the_same_listings(self):
        text = "apartment near the beach and a museum in Cascais"
        plan = self.loc.plan({"query": text, "filter": ["doc_type:listing", "city:lisboa"]})
        self.assertEqual(location.final_ids(plan), plan["ids_near"])
        plan = self.loc.plan({"query": "quiet flat in Cascais", "filter": ["doc_type:listing", "city:lisboa"]})
        self.assertEqual(location.final_ids(plan), plan["ids_m"])


class FilterTests(unittest.TestCase):
    QUERY = {"query": "q", "filter": ["doc_type:listing", "city:lisboa", "{!parent which=doc_type:listing}type:beach"]}

    def test_ids_become_a_filter_by_id_and_the_query_is_not_changed(self):
        q = run_p3.restricted(self.QUERY, ["listing_1", "listing_2"], drop_poi=False)
        self.assertEqual(q["filter"][-1], "{!terms f=id}listing_1,listing_2")
        self.assertEqual(len(self.QUERY["filter"]), 3)

    def test_the_manual_poi_filter_can_be_dropped(self):
        q = run_p3.restricted(self.QUERY, None, drop_poi=True)
        self.assertEqual(q["filter"], ["doc_type:listing", "city:lisboa"])
        self.assertEqual(run_p3.restricted(self.QUERY, None, drop_poi=False)["filter"], self.QUERY["filter"])

    def test_no_listing_matches_nothing(self):
        self.assertEqual(run_p3.restricted(self.QUERY, [], drop_poi=True)["filter"][-1], "{!terms f=id}none")

    def test_ids_of_the_index_have_the_prefix_of_the_listing_documents(self):
        self.assertEqual(run_p3.solr_id(123), "listing_123")

    def test_the_city_comes_from_the_filters(self):
        self.assertEqual(run_p3.city_of(self.QUERY), "lisboa")
        self.assertIsNone(run_p3.city_of({"filter": ["doc_type:listing"]}))


class BoostTests(unittest.TestCase):
    def table(self, **columns):
        n = len(next(iter(columns.values())))
        return pd.DataFrame(columns, index=[f"listing_{c}" for c in "abcdefg"[:n]])

    def test_a_near_listing_overtakes_a_far_one_ranked_just_above(self):
        geo = self.table(dist_beach=[2000.0, 0.0])
        self.assertEqual(run_p3.boosted(["listing_a", "listing_b"], geo, ["beach"], zones=False),
                         ["listing_b", "listing_a"])

    def test_the_boost_is_one_over_one_plus_distance_over_200_on_top_of_one_over_60_plus_rank(self):
        # rank 1 at d metres against rank 2 at 0 m: 1/(1+d/200)/61 > 1/62 only while d < 200 * (62/61 - 1) = 3.28 m
        ids = ["listing_a", "listing_b"]
        self.assertEqual(run_p3.boosted(ids, self.table(dist_beach=[3.0, 0.0]), ["beach"], zones=False), ids)
        self.assertEqual(run_p3.boosted(ids, self.table(dist_beach=[4.0, 0.0]), ["beach"], zones=False),
                         ["listing_b", "listing_a"])

    def test_equal_distances_keep_the_order(self):
        geo = self.table(dist_beach=[300.0, 300.0, 300.0])
        ids = ["listing_c", "listing_a", "listing_b"]
        self.assertEqual(run_p3.boosted(ids, geo, ["beach"], zones=False), ids)

    def test_without_a_concept_the_order_is_the_ranking(self):
        geo = self.table(dist_beach=[9000.0, 0.0])
        ids = ["listing_a", "listing_b"]
        self.assertEqual(run_p3.boosted(ids, geo, [], zones=False), ids)

    def test_a_listing_without_a_distance_goes_last(self):
        geo = self.table(dist_beach=[np.nan, 4000.0, 100.0])
        self.assertEqual(run_p3.boosted(["listing_a", "listing_b", "listing_c"], geo, ["beach"], zones=False)[-1],
                         "listing_a")

    def test_the_boosts_of_two_concepts_multiply(self):
        geo = self.table(dist_beach=[0.0, 400.0], dist_park=[4000.0, 0.0])
        self.assertEqual(run_p3.boosted(["listing_a", "listing_b"], geo, ["beach", "park"], zones=False),
                         ["listing_b", "listing_a"])  # 1 * 1/21 against 1/3 * 1

    def test_zones_replace_the_distance_only_for_the_zone_concepts(self):
        geo = self.table(dist_historic=[0.0, 1000.0], zone_historic_m=[1000.0, 0.0],
                         dist_beach=[0.0, 1000.0], zone_beach_m=[1000.0, 0.0])
        ids = ["listing_a", "listing_b"]
        self.assertEqual(run_p3.boosted(ids, geo, ["historic"], zones=False), ids)
        self.assertEqual(run_p3.boosted(ids, geo, ["historic"], zones=True), ["listing_b", "listing_a"])
        self.assertEqual(run_p3.boosted(ids, geo, ["beach"], zones=True), ids)  # beach has no zones in v3


class RunFileTests(unittest.TestCase):
    def test_a_run_file_is_in_the_trec_format_with_descending_scores(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p3_x.run"
            run_p3.write_run(path, {"L02": ["listing_9", "listing_8"], "L01": ["listing_1", "listing_2", "listing_3"]},
                             "p3_x")
            lines = [line.split(" ") for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([c[0] for c in lines], ["L01", "L01", "L01", "L02", "L02"])
        self.assertTrue(all(c[1] == "Q0" and c[5] == "p3_x" for c in lines))
        l01 = [(int(c[3]), float(c[4])) for c in lines if c[0] == "L01"]
        self.assertEqual([r for r, _ in l01], [1, 2, 3])
        self.assertTrue(all(l01[i][1] > l01[i + 1][1] for i in range(2)))


class FixedParametersTests(unittest.TestCase):
    """The parameters were fixed before any run (docs/p3-relevance-criteria.md): changing one afterwards is a decision
    to report, so it must not happen by accident."""

    def test_the_parameters_of_the_proposal(self):
        self.assertEqual((gf.RADIUS_M, gf.ZONE_EPS_M, gf.ZONE_MIN_POIS), (500, 200, 5))
        self.assertEqual((gf.MIN_SHARE, gf.MIN_CANDIDATES, gf.MAX_KM), (0.01, 200, 30))
        self.assertEqual((run_p3.BOOST_SCALE_M, run_p3.RRF_K, run_p3.RRF_DEPTH), (200, 60, 1000))
        self.assertEqual(run_p3.ZONE_CONCEPTS, {"historic"})
        self.assertEqual(run_p3.VARIANTS, ["v0", "vm", "v1", "v1_nofallback", "v2", "v3"])

    def test_every_concept_the_parser_knows_exists_in_the_features(self):
        self.assertEqual(set(qp.CONCEPT_WORDS), set(gf.CONCEPTS))


if __name__ == "__main__":
    unittest.main()
