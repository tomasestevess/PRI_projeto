# Relevance criteria of the P3 queries

**Fixed on 2026-12-17 by the owner of P3, before any P3 run was produced.** The P3 queries (`scripts/queries/p3/`,
`docs/topics/p3_topics.trec`) test whether the system can find out by itself the kind of POI and the municipality
that a query asks for (`p3_location`), and compare a hard filter with a boost by distance. They are never INs and
never test queries: they have their own runs (`runs/p3/`), pool, judgements and qrels (`evaluation/p3/`), they are
left out of the MAP of the INs and of the test queries, and no setting is chosen with them.

The systems only get the text of the query and the city filter (`city:lisboa` or `city:porto`, the metropolitan
area). Everything else in these criteria (the municipality, the POIs, the distance, the aspect asked for) is for
the raters only. Whatever P3 extracts from the text (the municipality, the concept, the distance) is not in the
query files.

## Parameters fixed before the first run

These come from `scripts/p3/geo_features.py` and `scripts/p3/query_parser.py`. They are not changed after the runs.

| Parameter | Value |
|---|---|
| "Near" (this document) | a POI of the asked type within **500 m**, in a straight line |
| Boost by distance | `1 / (1 + d / 200)`, with `d` in metres |
| Zones (clustering of POIs) | DBSCAN, 200 m, at least 5 POIs |
| Fallback to neighbouring municipalities | only if fewer than 1% of the listings of the municipality are near the concept; a neighbour is added only if it has at least 1% of listings near the concept; stops at 200 candidates or at 30 km |
| 1 km | only as a sensitivity analysis (see "Near misses" below) |

## How to judge

- The same rules as in `docs/relevance-criteria.md`: 1 relevant, 0 not relevant, one clear review is enough, if most
  reviews say the opposite it is not relevant, and "?" in the notes when the evidence is missing.
- Only the top 20 of each system is judged (pool depth 20). P@10 is complete; AP is computed on the judged
  listings only (an unjudged listing counts as not relevant), so it is approximate. The report says so.
- Judge every listing against the criteria, not against the other listings.
- A listing is relevant only if **all** the parts of its query hold. Each query has a part that is measured
  (place and distance) and, except L03, a part that is read from the text (the aspect).
- **Place.** Unlike T01–T11, "in Lisbon" or "in Porto" here is the **municipality** (`neighbourhood_group_cleansed`),
  not the whole metropolitan area. Finding it out from the text is what P3 tests. The only exception is L01, where
  the municipalities are written in the query.
- **Near.** The distance in the pool is the straight line between the coordinates of the listing and of the nearest
  POI of the asked type. Use that distance, not what the reviews say about walking times. A POI of the asked type
  is a POI whose type is one of the types listed in the query.
- **The aspect** (quiet, view, spacious) is judged from the description and the reviews, as in the INs and the
  test queries.
- The pool for these queries shows, next to each listing, its municipality and, for each type of POI that the
  query asks for, the nearest POI and its distance.

## Near misses

When a listing fails **only** the distance, because the nearest POI of the asked type is between 500 m and 1 km
away, and every other part holds, judge it 0 and write "NM" in the notes. The qrels that count are the ones with a
500 m radius. The NM listings are used afterwards to recompute the results with a 1 km radius, as a sensitivity
analysis.

## L01: Quiet near the beach, Lisbon

**Query:** "Quiet apartment close to the beach in Lisbon."

- **Relevant:** in the municipality of Lisboa, Oeiras or Cascais. A POI of type beach is within 500 m. The
  description or the reviews say the place is quiet.
- **Not relevant:** in any other municipality. Or no beach within 500 m. Or the reviews mainly complain about
  noise.
- **Doubtful:** one review says it is noisy and many say it is quiet. This is relevant.
- **Why those three municipalities:** the municipality of Lisboa has almost no listing near a beach, so "close to
  the beach in Lisbon" means the coast next to it. This is the widening that the proposal itself gives as the
  example ("praia em Lisboa" passa a incluir Oeiras e Cascais).

## L02: View near the beach, Cascais

**Query:** "Apartment with a view near the beach in Cascais."

- **Relevant:** in the municipality of Cascais. A POI of type beach is within 500 m. The description or the
  reviews say there is a view of the sea, the ocean, the beach or the coast.
- **Not relevant:** in any other municipality. Or no beach within 500 m. Or a view of something else only (the
  city, a garden, the pool, the street). Or just "nice view" with no sign of what is seen.
- **Doubtful:** "partial sea view" or "side sea view". This is relevant.

## L03: Museums, Lisbon (no aspect)

**Query:** "Apartment close to museums in Lisbon."

- **Relevant:** in the municipality of Lisboa. A POI of type museum is within 500 m. One museum is enough.
- **Not relevant:** in any other municipality. Or no museum within 500 m.
- **A control query:** it has no aspect read from the text, so the filter can win only by construction. It is kept
  to show that, where most listings (about three quarters) already have a museum near them, the filter changes
  little and the boost is what can change the ranking. It is reported apart from the other four.

## L04: Quiet near historic monuments, Sintra

**Query:** "Quiet apartment near historic monuments in Sintra."

- **Relevant:** in the municipality of Sintra. A POI of type monument, castle, church or memorial is within 500 m
  (the same list as IN1). The description or the reviews say the place is quiet.
- **Not relevant:** in any other municipality. Or no such POI within 500 m. Or the reviews mainly complain about
  noise.
- **Doubtful:** one review says it is noisy and many say it is quiet. This is relevant.

## L05: Spacious near a park and a supermarket, Porto

**Query:** "Spacious apartment near a park and a supermarket in Porto."

- **Relevant:** in the municipality of Porto (`neighbourhood_group_cleansed` PORTO). A POI of type park **and** a
  POI of type supermarket are both within 500 m. The description or the reviews say it is spacious or large.
- **Not relevant:** in any other municipality. Or only one of the two within 500 m. Or the reviews say it is
  small or cramped.
